# 叠层表图片 → AEDT XML

把板厂给的叠层表截图（就是那种 LAYER / THK / Typical THK / Dk / Df 的表格）变成 HFSS 3D Layout 能直接导入的叠层 XML。独立小工具，不依赖 AEDT，也不碰主程序 `HFSS_Stackup_Builder`。

Developer: **Yetaikunle**  
Copyright © 2026 Yetaikunle. All rights reserved.

## 为什么单独做一个

主程序是离线、无 Python 依赖的建模工具；识别图片要联网调视觉模型，两种东西的生命周期和失败模式都不一样，混在一起会让主程序变脆。这个工具只做"图片 → 可编辑的层表 → XML"，XML 交给主程序的 `Import stackup XML` 或 AEDT 的 `Layer Stackup → Import` 就行。

## 三种输入方式

| 方式 | 需要什么 | 适合场景 |
|---|---|---|
| **识别**（拖图 / Ctrl+V 粘贴图片） | 一个 OpenAI 兼容的视觉模型接口 + API Key | 手上只有 PPT/PDF 截图 |
| **粘贴表格文本** | 什么都不用 | 能从 Excel、PDF 里选中复制表格（最准，强烈推荐先试这个） |
| **导入 XML** | 什么都不用 | 在 AEDT 里改完的叠层，想反过来微调再导出 |

## 用法

```powershell
cd tools\stackup_image_to_xml
python stackup_image_to_xml.py
```

1. 拖一张叠层表截图到左边，或 `Ctrl+V` 粘贴剪贴板里的图。
2. 点 **识别**（第一次会让你填接口地址、API Key、模型名，存在 `vision_config.json`）。
3. 或者点 **粘贴表格文本**，把 Excel 里选中的表格粘进去 —— 这条路不联网、结果最稳。
4. 右边表格逐行核对，尤其看：`Typical THK` 是否被正确采用、阻焊层在不在、CORE 有没有识别成 core。
5. 底部会给出 `层数 / 铜层数 / 总厚`，和表底的"完成板厚"对一下（比如 1564 µm = 1.564 mm）。
6. 点 **导出 XML**，然后用主程序的 `Import stackup XML`，或直接在 AEDT 里 `Layer Stackup → Import`。

## 识别配置

`vision_config.json`（与程序同目录）：

```json
{
  "base_url": "https://ark.cn-beijing.volces.com/api/v3",
  "api_key": "你的 Key",
  "model": "你的视觉模型接入点 ID",
  "timeout": 120
}
```

任何 OpenAI 兼容的 `/chat/completions` 接口都能用，模型名填你账号下已开通的视觉模型。Key 存在本地明文文件里，别把这个文件传给别人。

## 识别规则（提示词里写死的）

- 厚度优先取 **Typical THK** 列，该列空着才取 THK 列里的数字（`min20μm` 取 20、`58+/-18μm` 取 58、`1/3oz` 按 11.6 µm 折算）。
- THK 和 Typical THK 冲突时以 Typical 为准（比如表里 `PP 1078 RC71` 那行 THK 写 360，Typical 是 82）。
- 铜层用 LAYER 列的层名，介质层用 LAYER DETAIL 的材料描述，上下阻焊层记成 `SM_TOP` / `SM_BOTTOM`。
- 介质层名重复时自动加 `_2`、`_3` 后缀，保证 XML 里层名唯一。

## 导出的 XML 长什么样

和主程序完全同一份代码（`stackup_xml.py`），所以：

- `<c:Control xmlns:c="http://www.ansys.com/control">` + `<Stackup schemaVersion="1.0">`
- `LengthUnit="um"`，厚度就是表里的微米数
- `COPPER` 只写电导率；每个铜层配一个自己的 `<层名>_FILL`（Dk=1）填充材料
- 介质层各带自己的 Dk/Df，导入 AEDT 后直接生效
- 两端补 0 厚 AIR、末尾 `Outline` 收尾

## 测试与打包

```powershell
python -m unittest test_recognizer      # 17 个用例，含整张 EM-890K 表的回归
pyinstaller packaging\StackupImageToXml.spec --noconfirm   # 出一份 onedir 包
```

打包时会把 `HFSS_Stackup_Builder\stackup_xml.py` 复制进 `builder` 目录，保证格式和主程序永远一致；主程序那边改了 XML 写法，这个工具重新打包就能跟上。

## 已知限制

- 视觉识别对合并单元格、跨页表格、手写标注不敏感，识别完必须人工过一遍。
- 阻焊层的 Df 表里常常空着，工具默认给 0.02，可自行改。
- 铜箔类型（HVLP/RTF）只做记录，XML 里铜材料统一是 `COPPER` —— AEDT 的叠层 XML 没有粗铜字段。
