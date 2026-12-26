# T-Pose Character App

**วางภาพ T-pose บนหน้าเว็บในเครื่อง แล้วได้ตัวละครที่เล่นได้เลย** เป็นส่วนเสริมของ [ComfyUI-TPose-Character](https://github.com/poppod-studio/ComfyUI-TPose-Character) ใช้ ComfyUI ของคุณเองทำงานให้ โดยไม่ต้องเปิดหน้าต่อ node

[English](README.md)

![แอปพร้อมตัวละครที่ทำเสร็จแล้ว](docs/images/app.jpg)

- ตรวจว่า ComfyUI มี node และโมเดลครบ ถ้าขาดจะบอกชื่อ
- เลือกได้ว่าภาพต้นแบบเป็นแสงเงานุ่มหรือ low poly และอยากได้ตัวละครผิวเรียบหรือ low poly
- แสดงจุดข้อต่อที่วัดได้ภายในไม่กี่วินาที ภาพไม่ดียกเลิกได้ก่อน
- เล่นเกมที่ทำเสร็จบนหน้าเว็บได้ทันที โหลด zip, GLB และ FBX (สำหรับ Unity, Unreal, Blender) ได้
- เก็บตัวละครที่เคยทำไว้

## ติดตั้ง

ติดตั้ง [ComfyUI-TPose-Character](https://github.com/poppod-studio/ComfyUI-TPose-Character) และโมเดลให้เรียบร้อยก่อน แล้วใช้ Python 3.10 ขึ้นไป

```bash
git clone https://github.com/poppod-studio/tpose-character-app
cd tpose-character-app
pip install -r requirements.txt
python app.py
```

เปิด http://127.0.0.1:8200

| ตัวเลือก | ความหมาย |
|---|---|
| `--comfy http://192.168.1.20:8188` | ใช้ ComfyUI ที่อยู่อีกเครื่อง (เครื่องนั้นต้องเปิดด้วย `--listen`) |
| `--port 8300` | เปลี่ยน port ของหน้าเว็บ |
| `--data D:\characters` | ที่เก็บผลงาน (ปกติคือ `runs/`) |
| `--host 0.0.0.0` | ให้อุปกรณ์อื่นในเครือข่ายเปิดหน้าเว็บได้ **ไม่มีรหัสผ่าน** ใช้เฉพาะในเครือข่ายที่ไว้ใจ |

## ควรรู้

- ภาพต้นแบบต้องเป็นอย่างไร พร้อม prompt สำหรับคัดลอก: [ภาพต้นแบบ](https://github.com/poppod-studio/ComfyUI-TPose-Character/blob/main/docs/picture.th.md)
- หนึ่งตัวใช้เวลาราว 8 นาที บน RX 7800 XT ถ้าสั่งหลายตัวจะรอคิวใน ComfyUI
- แอปส่งข้อมูลไปที่ ComfyUI ที่ระบุเท่านั้น
- ภาพจะถูกคัดลอกไปที่โฟลเดอร์ `input` ของ ComfyUI และผลงานยังอยู่ที่ `output/3d` ปุ่ม**ลบ**ในแอปลบเฉพาะสำเนาของแอป
- ถ้า workflow ใน ComfyUI-TPose-Character มีรุ่นใหม่ ให้คัดลอก `example_workflows/api/tpose_sheet_to_character.json` มาทับ `workflow.json`

## สัญญาอนุญาต

GPL-3.0 ตัวละครสร้างด้วย Hunyuan3D-2mv ซึ่งสัญญา**ไม่ครอบคลุม** EU, UK และเกาหลีใต้ รวมถึงผลงานที่ได้ด้วย ดู[รายละเอียด](https://github.com/poppod-studio/ComfyUI-TPose-Character/blob/main/THIRD_PARTY_NOTICES.md)
