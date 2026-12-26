"""T-Pose Character App: a small local web page that drives your own ComfyUI.

    python app.py                                      # ComfyUI on this computer
    python app.py --comfy http://192.168.1.20:8188     # ComfyUI on another computer

All work happens in ComfyUI (nodes from ComfyUI-TPose-Character). This program uploads the picture, follows the
progress and collects the results in runs/<id>/.
"""
import argparse
import asyncio
import json
import logging
import math
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

HERE = Path(__file__).parent
MAX_UPLOAD = 40 * 2**20
STAGES = ("check", "shape", "materials", "build")
LOOKS = ("smooth", "low poly")
# seconds per node class, measured once on an RX 7800 XT; only used to make the progress bar move evenly
SECONDS = json.loads((HERE / "seconds.json").read_text())


class ComfyError(Exception):
    """a problem the user can read and fix"""


def stage_of(workflow):
    """node id -> stage. The nodes between the sheet and the shape make the shape, those after it the material map."""
    links = {k: [v[0] for v in n["inputs"].values() if isinstance(v, list)] for k, n in workflow.items()}

    def before(k, seen=None):
        seen = set() if seen is None else seen
        for p in links[k]:
            if p not in seen:
                seen.add(p)
                before(p, seen)
        return seen
    build = next(k for k, n in workflow.items() if n["class_type"] == "TPoseBuildCharacter")
    shape = workflow[build]["inputs"]["shape"][0]
    first = {k for k, n in workflow.items() if n["class_type"] in ("LoadImage", "TPoseSheet")}
    shapes, mats = before(shape) | {shape}, before(build)
    out = {}
    for k in workflow:
        reads_sheet = links[k] and all(p in first for p in links[k])
        if k in first or (reads_sheet and workflow[k]["class_type"].startswith("Preview")): out[k] = "check"
        elif k in shapes: out[k] = "shape"
        elif k in mats: out[k] = "materials"
        else: out[k] = "build"
    return out


def reader_of(workflow, cls, slot):
    """the preview node that shows output `slot` of node class `cls`"""
    src = next(k for k, n in workflow.items() if n["class_type"] == cls)
    return next(k for k, n in workflow.items() if n["class_type"].startswith("Preview") and [src, slot] in n["inputs"].values())


class App:
    def __init__(self, comfy, data):
        self.comfy = comfy.rstrip("/")
        self.data = Path(data)
        self.data.mkdir(parents=True, exist_ok=True)
        self.workflow = json.loads((HERE / "workflow.json").read_text())
        self.stage = stage_of(self.workflow)
        self.jobs, self.tasks, self.http = {}, {}, None
        for f in self.data.glob("*/job.json"):
            job = json.loads(f.read_text())
            if job["state"] in ("queued", "running"): job.update(state="failed", error="The app was closed while this character was being made.")
            self.jobs[job["id"]] = job

    # ---------------------------------------------------------------- ComfyUI
    async def call(self, path, data=None, raw=False):
        try:
            async with self.http.request("GET" if data is None else "POST", self.comfy + path, **({} if data is None else {"json": data} if isinstance(data, dict) else {"data": data})) as r:
                if r.status != 200:
                    raise ComfyError(self.explain(await r.text(), r.status))
                return await r.read() if raw else await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise ComfyError(f"ComfyUI does not answer at {self.comfy}. Is it running?") from e

    @staticmethod
    def explain(text, status):
        try:
            d = json.loads(text)
            parts = [d["error"]["message"]] + [e["message"] + ": " + e.get("details", "") for n in d.get("node_errors", {}).values() for e in n["errors"]]
            return "ComfyUI refused the workflow. " + "; ".join(parts)
        except (ValueError, KeyError, TypeError):
            return f"ComfyUI answered with error {status}."

    async def missing(self):
        """nodes and model files the workflow needs and this ComfyUI does not have"""
        info = await self.call("/object_info")
        nodes = sorted({n["class_type"] for n in self.workflow.values()} - set(info))
        files = set()
        for n in self.workflow.values():
            sp = info.get(n["class_type"])
            if not sp or n["class_type"] == "LoadImage": continue
            inputs = {**(sp["input"].get("required") or {}), **(sp["input"].get("optional") or {})}
            for k, v in n["inputs"].items():
                if isinstance(v, str) and k in inputs and re.search(r"\.(safetensors|ckpt|pt|pth)$", v):
                    d = inputs[k]
                    have = d[0] if isinstance(d[0], list) else (d[1].get("options") or [])
                    if v not in have: files.add(v)
        return nodes, sorted(files)

    # ---------------------------------------------------------------- jobs
    def save(self, job):
        (self.data / job["id"] / "job.json").write_text(json.dumps(job, indent=1))

    def public(self, job):
        j = {k: job.get(k) for k in ("id", "name", "state", "stage", "error", "info", "created", "seconds", "files")}
        j["progress"] = round(self.progress(job), 3)
        return j

    def progress(self, job):
        """share of the work done; inside a node it creeps towards the end of that node"""
        if job["state"] == "done": return 1.
        cost = {k: SECONDS.get(n["class_type"], .2) for k, n in self.workflow.items()}
        done = sum(cost[k] for k in job.get("nodes_done", []))
        if job.get("node") in cost and job.get("node") not in job.get("nodes_done", []):
            t = cost[job["node"]]
            done += t * .95 * (1 - math.exp(-1.5 * (time.time() - job["node_since"]) / t))
        return min(.99, done / sum(cost.values()))

    async def start(self, image, filename, name, picture="smooth", style="smooth"):
        nodes, files = await self.missing()
        if nodes or files:
            raise ComfyError("ComfyUI is not ready. " + " ".join(["Missing nodes: " + ", ".join(nodes) + "."] * bool(nodes) + ["Missing model files: " + ", ".join(files) + "."] * bool(files)))
        jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        folder = self.data / jid
        folder.mkdir()
        ext = Path(filename).suffix.lower() if re.fullmatch(r"\.(png|jpe?g|webp)", Path(filename).suffix.lower()) else ".png"
        (folder / f"sheet{ext}").write_bytes(image)
        job = self.jobs[jid] = {"id": jid, "name": name, "state": "queued", "stage": "check", "created": time.time(), "nodes_done": [], "files": {"sheet": f"sheet{ext}"}}
        self.save(job)
        try:
            form = aiohttp.FormData()
            form.add_field("image", image, filename=f"tpose_{jid}{ext}", content_type="application/octet-stream")
            up = await self.call("/upload/image", form)
            wf = json.loads(json.dumps(self.workflow))
            for n in wf.values():
                if n["class_type"] == "LoadImage": n["inputs"]["image"] = up["name"]
                if n["class_type"] == "TPoseSheet": n["inputs"].update(name=name, picture=picture)
                if n["class_type"] == "TPoseBuildCharacter": n["inputs"]["style"] = style
            job["client"] = uuid.uuid4().hex
            ws = await self.connect(job)                                         # listen before queueing, or the first messages are lost
            job["prompt"] = (await self.call("/prompt", {"prompt": wf, "client_id": job["client"]}))["prompt_id"]
        except ComfyError as e:
            self.finish(job, "failed", str(e))
            raise
        self.tasks[jid] = asyncio.create_task(self.follow(job, ws))
        return job

    async def connect(self, job):
        try:
            return await self.http.ws_connect(self.comfy.replace("http", "ws", 1) + f"/ws?clientId={job['client']}", heartbeat=30, max_msg_size=0)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None                                                          # the history is asked instead

    async def follow(self, job, ws):
        try:
            while job["state"] in ("queued", "running"):
                if ws is not None:
                    try:
                        msg = await ws.receive(timeout=20)
                    except asyncio.TimeoutError:
                        msg = None
                    if msg is not None and msg.type == aiohttp.WSMsgType.TEXT: self.on_message(job, json.loads(msg.data))
                    elif msg is not None and msg.type != aiohttp.WSMsgType.BINARY: ws = None
                    elif msg is None: await self.ask_history(job)
                else:
                    await asyncio.sleep(3)
                    await self.ask_history(job)
                    if job["state"] in ("queued", "running"): ws = await self.connect(job)
                if job.pop("fetch_check", None): await self.fetch_check(job)
                if job.pop("fetch_all", None): await self.fetch_all(job)
        except ComfyError as e:
            self.finish(job, "failed", str(e))
        except Exception:
            logging.exception("job %s", job["id"])
            self.finish(job, "failed", "The app had an unexpected problem. Details are in its console window.")
        finally:
            if ws is not None: await ws.close()
            self.tasks.pop(job["id"], None)

    def on_message(self, job, m):
        d = m.get("data") or {}
        if d.get("prompt_id") != job.get("prompt"): return
        t = m["type"]
        if t == "execution_start": job.update(state="running", started=time.time())
        elif t == "execution_cached": job["nodes_done"] += [n for n in d["nodes"] if n in self.workflow]
        elif t == "executing" and d.get("node") in self.workflow:
            if job.get("node"): job["nodes_done"].append(job["node"])
            job.update(state="running", node=d["node"], node_since=time.time(), stage=max(job["stage"], self.stage[d["node"]], key=STAGES.index))
        elif t == "executed":
            job.setdefault("outputs", {})[d["node"]] = d.get("output") or {}
            if self.stage.get(d["node"]) == "check": job["fetch_check"] = True
        elif t == "execution_error": self.finish(job, "failed", self.readable(d))
        elif t == "execution_interrupted": self.finish(job, "cancelled", None)
        elif t == "execution_success": job["fetch_all"] = True

    @staticmethod
    def readable(d):
        text = (d.get("exception_message") or "unknown error").strip()
        return text if d.get("node_type") == "TPoseSheet" else f"{d.get('node_type')}: {text}"

    async def ask_history(self, job):
        """used when the live connection is lost"""
        h = (await self.call(f"/history/{job['prompt']}")).get(job["prompt"])
        if h:
            job["outputs"] = h["outputs"]
            bad = [m for m in h["status"]["messages"] if m[0] in ("execution_error", "execution_interrupted")]
            if bad and bad[0][0] == "execution_error": self.finish(job, "failed", self.readable(bad[0][1]))
            elif bad: self.finish(job, "cancelled", None)
            else: job["fetch_all"] = True
            return
        q = await self.call("/queue")
        if job["prompt"] not in [x[1] for x in q["queue_running"] + q["queue_pending"]]:
            raise ComfyError("ComfyUI no longer knows this job. It was probably restarted. Please start again.")

    async def fetch(self, job, item, name):
        q = urlencode({k: item.get(k, "") for k in ("filename", "subfolder", "type")})
        (self.data / job["id"] / name).write_bytes(await self.call("/view?" + q, raw=True))

    async def fetch_check(self, job):
        out = job["outputs"]
        im = out.get(reader_of(self.workflow, "TPoseSheet", 1), {}).get("images")
        if im and "measured" not in job["files"]:
            await self.fetch(job, im[0], "measured.png")
            job["files"]["measured"] = "measured.png"
        job["info"] = "\n".join(out.get(reader_of(self.workflow, "TPoseSheet", 2), {}).get("text", [])) or job.get("info")
        self.save(job)

    async def fetch_all(self, job):
        out = job["outputs"]
        await self.fetch_check(job)
        for slot, key in ((1, "texture"), (2, "sprites")):
            im = out.get(reader_of(self.workflow, "TPoseBuildCharacter", slot), {}).get("images")
            if im: await self.fetch(job, im[0], key + ".png"); job["files"][key] = key + ".png"
        build = next(k for k, n in self.workflow.items() if n["class_type"] == "TPoseBuildCharacter")
        saved = next(v[0] for v in out[build].values() if isinstance(v, list) and v and isinstance(v[0], dict) and v[0].get("filename", "").endswith(".glb"))
        slug = re.sub(r"[^\w-]+", "_", job["name"]).strip("_") or "character"
        for ext in ("glb", "zip"):
            await self.fetch(job, {**saved, "filename": saved["filename"][:-3] + ext}, f"{slug}.{ext}")
            job["files"][ext] = f"{slug}.{ext}"
        try:                                                                                 # the FBX and its texture must keep their names: one refers to the other
            pair = [saved["filename"][:-3] + e for e in ("fbx", "jpg")]
            for n in pair: await self.fetch(job, {**saved, "filename": n}, n)
            with zipfile.ZipFile(self.data / job["id"] / f"{slug}_fbx.zip", "w", zipfile.ZIP_DEFLATED) as z:
                for n in pair: z.write(self.data / job["id"] / n, n); (self.data / job["id"] / n).unlink()
            job["files"]["fbx"] = f"{slug}_fbx.zip"
        except ComfyError: pass                                                              # nodes from before the FBX export
        job["files"]["play"] = await asyncio.to_thread(self.unpack, self.data / job["id"], f"{slug}.zip")
        self.finish(job, "done", None)

    @staticmethod
    def unpack(folder, name):
        """extract the game next to the zip; only plain relative paths are accepted"""
        target = folder / "play"
        with zipfile.ZipFile(folder / name) as z:
            for i in z.infolist():
                p = PurePosixPath(i.filename)
                if p.is_absolute() or ".." in p.parts or "\\" in i.filename or ":" in i.filename: raise ComfyError("The game zip contains an unexpected path.")
            z.extractall(target)
        return next(target.glob("*/index.html")).relative_to(folder).as_posix()

    def finish(self, job, state, error):
        job.update(state=state, error=error, seconds=round(time.time() - job.get("started", job["created"])))
        for k in ("outputs", "node", "node_since", "client"): job.pop(k, None)
        self.save(job)

    # ---------------------------------------------------------------- pages
    async def status(self, request):
        try:
            nodes, files = await self.missing()
            return web.json_response({"comfy": self.comfy, "ok": not nodes and not files, "missing_nodes": nodes, "missing_files": files})
        except ComfyError as e:
            return web.json_response({"comfy": self.comfy, "ok": False, "error": str(e)})

    async def create(self, request):
        image, filename, name, look = None, "", "character", {"picture": "smooth", "style": "smooth"}
        async for part in await request.multipart():
            if part.name == "image": image, filename = await part.read(decode=False), part.filename or ""
            elif part.name == "name": name = (await part.text()).strip()[:40] or name
            elif part.name in look: look[part.name] = await part.text()
        if not image: return web.json_response({"error": "Choose a picture first."}, status=400)
        if len(image) > MAX_UPLOAD: return web.json_response({"error": "The picture is larger than 40 MB."}, status=400)
        if not set(look.values()) <= set(LOOKS): return web.json_response({"error": "picture and style must be one of: " + ", ".join(LOOKS)}, status=400)
        try:
            return web.json_response(self.public(await self.start(bytes(image), filename, name, **look)))
        except ComfyError as e:
            return web.json_response({"error": str(e)}, status=502)

    def find(self, request):
        job = self.jobs.get(request.match_info["id"])
        if not job: raise web.HTTPNotFound()
        return job

    async def listing(self, request): return web.json_response([self.public(j) for j in sorted(self.jobs.values(), key=lambda j: -j["created"])])

    async def one(self, request): return web.json_response(self.public(self.find(request)))

    async def cancel(self, request):
        job = self.find(request)
        if job["state"] in ("queued", "running") and job.get("prompt"):
            q = await self.call("/queue")
            if job["prompt"] in [x[1] for x in q["queue_running"]]: await self.call("/interrupt", {"prompt_id": job["prompt"]}, raw=True)
            else:
                await self.call("/queue", {"delete": [job["prompt"]]}, raw=True)
                self.finish(job, "cancelled", None)
        return web.json_response(self.public(job))

    async def delete(self, request):
        job = self.find(request)
        if job["state"] in ("queued", "running"): return web.json_response({"error": "Cancel it first."}, status=409)
        shutil.rmtree(self.data / job["id"])
        del self.jobs[job["id"]]
        return web.json_response({})

    async def file(self, request):
        job = self.find(request)
        root = (self.data / job["id"]).resolve()
        p = (root / request.match_info["path"]).resolve()
        if root not in p.parents or not p.is_file() or p.name == "job.json": raise web.HTTPNotFound()
        return web.FileResponse(p, headers={"Cache-Control": "no-cache"})

    async def index(self, request): return web.FileResponse(HERE / "static/index.html", headers={"Cache-Control": "no-cache"})

    async def session(self, app):
        self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=8, sock_read=120))
        yield
        for t in list(self.tasks.values()): t.cancel()
        await self.http.close()

    def server(self):
        @web.middleware
        async def same_site(request, handler):
            """other web pages must not be able to start jobs"""
            origin = request.headers.get("Origin")
            if request.method != "GET" and origin and origin.split("//")[-1] != request.host: raise web.HTTPForbidden()
            return await handler(request)
        a = web.Application(client_max_size=MAX_UPLOAD + 2**20, middlewares=[same_site])
        a.cleanup_ctx.append(self.session)
        a.add_routes([web.get("/", self.index), web.get("/api/status", self.status), web.get("/api/jobs", self.listing), web.post("/api/jobs", self.create),
                      web.get("/api/jobs/{id}", self.one), web.post("/api/jobs/{id}/cancel", self.cancel), web.delete("/api/jobs/{id}", self.delete), web.get("/runs/{id}/{path:.+}", self.file)])
        return a


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--comfy", default="http://127.0.0.1:8188", help="address of ComfyUI")
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 lets other computers in your network use the app; there is no password")
    p.add_argument("--port", type=int, default=8200)
    p.add_argument("--data", default=str(HERE / "runs"), help="folder for the results")
    a = p.parse_args()
    logging.basicConfig(level=logging.WARNING)
    print(f"Open http://{'127.0.0.1' if a.host == '0.0.0.0' else a.host}:{a.port}   (ComfyUI: {a.comfy})")
    web.run_app(App(a.comfy, a.data).server(), host=a.host, port=a.port, print=None)


if __name__ == "__main__":
    main()
