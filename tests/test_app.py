"""The app against a small stand-in for ComfyUI: no GPU, a few seconds."""
import asyncio
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).parent.parent))
import app as A  # noqa: E402

WF = json.loads((Path(A.__file__).parent / "workflow.json").read_text())
FIND = lambda c: next(k for k, n in WF.items() if n["class_type"] == c)


def game_zip(evil=False):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("../evil.txt" if evil else "doll/index.html", "<p>game</p>")
    return b.getvalue()


class FakeComfy:
    def __init__(self, mode="ok"): self.mode, self.sockets, self.prompt, self.history, self.zip, self.interrupted = mode, {}, None, {}, game_zip(mode == "evil"), False

    def app(self):
        a = web.Application()
        a.add_routes([web.get("/object_info", self.info), web.post("/upload/image", self.upload), web.post("/prompt", self.queue), web.get("/ws", self.ws), web.get("/view", self.view), web.get("/queue", self.q), web.post("/interrupt", self.stop), web.get("/history/{id}", self.hist)])
        return a

    async def info(self, r):
        out = {}
        for n in WF.values():
            req = out.setdefault(n["class_type"], {"input": {"required": {}}})["input"]["required"]
            for k, v in n["inputs"].items():
                opts = req.setdefault(k, ["COMBO", {"options": []}])[1]["options"]
                if not (self.mode == "nomodel" and "hunyuan" in str(v)): opts.append(v)
        if self.mode == "nonode": del out["TPoseSheet"]
        return web.json_response(out)

    async def upload(self, r):
        async for p in await r.multipart(): await p.read()
        return web.json_response({"name": "up.png"})

    async def ws(self, r):
        s = web.WebSocketResponse(); await s.prepare(r); self.sockets[r.query["clientId"]] = s
        async for _ in s: pass
        return s

    async def queue(self, r):
        d = await r.json(); self.prompt = d["prompt"]; assert self.prompt[FIND("LoadImage")]["inputs"]["image"] == "up.png"
        self.task = asyncio.create_task(self.run(self.sockets.get(d["client_id"]))); return web.json_response({"prompt_id": "p1"})

    async def run(self, ws):
        send = lambda t, **d: ws.send_json({"type": t, "data": {"prompt_id": "p1", **d}}); m, i = (A.reader_of(WF, "TPoseSheet", s) for s in (1, 2)); im = [{"filename": "a.png", "subfolder": "", "type": "temp"}]
        outs = {m: {"images": im}, i: {"text": ["arm span 0.80"]}, A.reader_of(WF, "TPoseBuildCharacter", 1): {"images": im}, A.reader_of(WF, "TPoseBuildCharacter", 2): {"images": im}, FIND("TPoseBuildCharacter"): {"3d": [{"filename": "Doll_00001_.glb", "subfolder": "3d/Doll", "type": "output"}]}}
        if self.mode == "drop":
            await ws.close(); await asyncio.sleep(.2); self.history = {"p1": {"outputs": outs, "status": {"messages": []}}}; return
        await send("execution_start"); await send("executing", node=FIND("TPoseSheet"))
        if self.mode == "badpose": await send("execution_error", node_type="TPoseSheet", exception_message="This sheet cannot be used: not a T-pose"); return
        for k in (m, i): await send("executed", node=k, output=outs[k])
        await send("executing", node=FIND("KSampler"))
        if self.mode == "slow":
            while not self.interrupted: await asyncio.sleep(.02)
            await send("execution_interrupted"); return
        for k, o in outs.items(): await send("executed", node=k, output=o)
        await send("execution_success")

    async def view(self, r): return web.Response(body=self.zip if r.query["filename"].endswith(".zip") else b"data:" + r.query["filename"].encode())
    async def q(self, r): return web.json_response({"queue_running": [[0, "p1"]], "queue_pending": []})
    async def stop(self, r): self.interrupted = True; return web.Response()
    async def hist(self, r): return web.json_response(self.history)


def scenario(mode, tmp_path, body, until=("done", "failed", "cancelled")):
    async def go():
        fake = TestServer(FakeComfy(mode).app()); await fake.start_server()
        async with TestClient(TestServer(A.App(str(fake.make_url("")), tmp_path).server())) as c:
            f = FormData(); f.add_field("name", "Doll"); f.add_field("image", b"picture", filename="x.png"); r = await c.post("/api/jobs", data=f); j = await r.json()
            for _ in range(400):
                if r.status != 200 or j["state"] in until: break
                await asyncio.sleep(.02); j = await (await c.get(f"/api/jobs/{j['id']}")).json()
            await body(c, j, r.status)
        await fake.close()
    asyncio.run(go())


@pytest.mark.parametrize("mode", ["ok", "drop"])
def test_picture_to_files(tmp_path, mode):
    async def body(c, j, code):
        assert j["state"] == "done" and j["progress"] == 1 and j["info"] == "arm span 0.80", j
        for k in ("sheet", "measured", "texture", "sprites", "glb", "fbx", "zip", "play"): assert (await c.get(f"/runs/{j['id']}/{j['files'][k]}")).status == 200, k
        assert await (await c.get(f"/runs/{j['id']}/{j['files']['glb']}")).read() == b"data:Doll_00001_.glb"
        assert zipfile.ZipFile(io.BytesIO(await (await c.get(f"/runs/{j['id']}/{j['files']['fbx']}")).read())).namelist() == ["Doll_00001_.fbx", "Doll_00001_.jpg"]
        for bad in ("job.json", "%2e%2e/%2e%2e/app.py", "../x"): assert (await c.get(f"/runs/{j['id']}/{bad}")).status == 404
        assert (await c.delete(f"/api/jobs/{j['id']}")).status == 200 and not list(tmp_path.iterdir())
    scenario(mode, tmp_path, body)


def test_bad_pose_is_explained(tmp_path):
    async def body(c, j, code): assert j["state"] == "failed" and "not a T-pose" in j["error"]
    scenario("badpose", tmp_path, body)


@pytest.mark.parametrize("mode,word", [("nomodel", "hunyuan3d-dit-v2-mv.safetensors"), ("nonode", "TPoseSheet")])
def test_incomplete_comfyui_is_explained(tmp_path, mode, word):
    async def body(c, j, code): assert code == 502 and word in j["error"] and not list(tmp_path.iterdir()); s = await (await c.get("/api/status")).json(); assert not s["ok"]
    scenario(mode, tmp_path, body)


def test_unsafe_zip_is_refused(tmp_path):
    async def body(c, j, code): assert j["state"] == "failed" and "unexpected path" in j["error"] and not (tmp_path / "evil.txt").exists()
    scenario("evil", tmp_path, body)


def test_cancel(tmp_path):
    async def body(c, j, code):
        assert 0 < j["progress"] < 1; await c.post(f"/api/jobs/{j['id']}/cancel")
        for _ in range(200):
            j = await (await c.get(f"/api/jobs/{j['id']}")).json()
            if j["state"] == "cancelled": break
            await asyncio.sleep(.02)
        assert j["state"] == "cancelled" and "measured" in j["files"]
    scenario("slow", tmp_path, _wait_shape(body), until=("running",))


def _wait_shape(body):
    async def inner(c, j, code):
        for _ in range(200):
            j = await (await c.get(f"/api/jobs/{j['id']}")).json()
            if j["stage"] == "shape" and "measured" in j["files"]: break
            await asyncio.sleep(.02)
        await body(c, j, code)
    return inner


@pytest.mark.parametrize("sent,want", [({}, ("smooth", "smooth")), ({"picture": "low poly", "style": "low poly"}, ("low poly", "low poly")), ({"picture": "cubist"}, None)])
def test_look_reaches_the_workflow(tmp_path, sent, want):
    async def go():
        comfy = FakeComfy(); fake = TestServer(comfy.app()); await fake.start_server()
        async with TestClient(TestServer(A.App(str(fake.make_url("")), tmp_path).server())) as c:
            f = FormData(); f.add_field("image", b"picture", filename="x.png"); [f.add_field(k, v) for k, v in sent.items()]; r = await c.post("/api/jobs", data=f)
            if want is None: assert r.status == 400 and "low poly" in (await r.json())["error"] and comfy.prompt is None
            else: assert r.status == 200 and (comfy.prompt[FIND("TPoseSheet")]["inputs"]["picture"], comfy.prompt[FIND("TPoseBuildCharacter")]["inputs"]["style"]) == want
        await fake.close()
    asyncio.run(go())


def test_no_comfyui(tmp_path):
    async def go():
        async with TestClient(TestServer(A.App("http://127.0.0.1:9", tmp_path).server())) as c:
            s = await (await c.get("/api/status")).json(); assert not s["ok"] and "does not answer" in s["error"]
            assert (await c.get("/")).status == 200
            assert (await c.post("/api/jobs", headers={"Origin": "http://evil.example"})).status == 403
    asyncio.run(go())
