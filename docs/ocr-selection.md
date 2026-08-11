# SmartLab OCR selection

SmartLab uses custom measurement grids that frequently expose no usable UIA
edit controls. OCR is therefore limited to semantic discovery and readback;
every click/type action remains frame-bound in `RuntimeV2`.

## Local screen

The screen uses recorded `General Measurement` dialogs only. It does not
attach to SmartLab or issue UI input.

| Candidate | Input | Required labels on five recorded dialogs | Mean time |
| --- | --- | --- | --- |
| RapidOCR PP-OCRv6 default | full SmartLab frame | `Start` was read as `. Star`; 0/5 exact header sets | about 5.6 s |
| RapidOCR PP-OCRv6, English configuration | table crop ×3 | 5/5 | about 2.8 s |
| RapidOCR PP-OCRv6 default | table crop ×3, coordinates mapped back | 5/5 | about 2.7 s |

The English configuration did not produce a measurable improvement over the
default model for the English SmartLab controls. PaddleOCR, EasyOCR, and
Tesseract were not installed locally; adding one would add large runtime/model
dependencies without outperforming the lighter candidate on this data.

Decision: retain RapidOCR and use the dedicated crop/3× region strategy for
the first measurement row (plus a separate scan-mode crop during readback).
The regions are normalized to the captured SmartLab frame and are only used
after the workflow has confirmed that the General Measurement dialog is open.
A failed lookup remains a safe stop, never a fallback to guessed coordinates.

## Repeat the screen

From the project directory, use five or more recorded dialog frames:

```powershell
python benchmark/ocr_screen.py `
  artifacts_Si/frames/frame_000004.png `
  artifacts_Si/frames/frame_000008.png `
  artifacts_Si/frames/frame_000012.png `
  artifacts_Si/frames/frame_000016.png `
  artifacts_Si/frames/frame_000017.png `
  --output artifacts_Si/ocr_screen.json
```

Promotion criterion: a candidate must recognize every required first-row
header and value on all recorded frames, map its boxes back to the correct
source-frame region, and have no worse median latency than the current
table-region implementation. Only then should it replace `RapidOCREngine`.
