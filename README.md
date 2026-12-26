# T-Pose Character App

**Drop a T-pose picture on a local web page, get a playable character.** An optional front end for [ComfyUI-TPose-Character](https://github.com/poppod-studio/ComfyUI-TPose-Character): it runs the workflow in your own ComfyUI, so you never have to open the node editor.

[ภาษาไทย](README.th.md)

![the app with a finished character](docs/images/app.jpg)

- checks that ComfyUI has every node and model, and names what is missing
- lets you say whether the picture is softly shaded or drawn in low poly, and whether the character should be smooth or low poly
- shows the measured joints after a few seconds, so a bad picture can be cancelled early
- plays the finished game on the page, with downloads for the zip, the GLB and the FBX (Unity, Unreal, Blender)
- keeps your earlier characters

## Install

First set up [ComfyUI-TPose-Character](https://github.com/poppod-studio/ComfyUI-TPose-Character) with its models. Then, with Python 3.10 or newer:

```bash
git clone https://github.com/poppod-studio/tpose-character-app
cd tpose-character-app
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:8200.

| Option | Meaning |
|---|---|
| `--comfy http://192.168.1.20:8188` | ComfyUI on another computer (it must run with `--listen`) |
| `--port 8300` | another port for the page |
| `--data D:\characters` | where results are kept (default: `runs/`) |
| `--host 0.0.0.0` | lets other devices in your network open the page. **There is no password**, so only do this in a network you trust |

## Notes

- What the picture must look like, with prompts to copy: [the picture](https://github.com/poppod-studio/ComfyUI-TPose-Character/blob/main/docs/picture.md).
- One character takes about 8 minutes on an RX 7800 XT. Jobs wait in ComfyUI's own queue.
- Nothing is sent anywhere except to the ComfyUI address you give.
- The picture is also copied into ComfyUI's `input` folder and the results stay in its `output/3d` folder. **Delete** in the app removes only the app's own copy.
- After an update of the workflow in ComfyUI-TPose-Character, copy `example_workflows/api/tpose_sheet_to_character.json` over `workflow.json`. Seeds, triangle count and model file names can be changed there too.
- Tests: `pip install pytest`, then `python -m pytest tests` (no GPU needed).

## Licence

GPL-3.0. The characters are made with Hunyuan3D-2mv, whose licence does **not** cover the EU, the UK and South Korea, not even for the results. See [the notices of ComfyUI-TPose-Character](https://github.com/poppod-studio/ComfyUI-TPose-Character/blob/main/THIRD_PARTY_NOTICES.md).
