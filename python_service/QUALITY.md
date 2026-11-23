# 图片质量筛选接口（BRISQUE）

基于 [brisque](https://pypi.org/project/brisque/) 实现，集成在统一 Python 服务中，供 Java 后端在导入数据集的"重复检测"之后调用。
用 BRISQUE 计算每张图的无参考质量分数（分数越高越差：模糊、失真、噪点高），把分数超阈值的图片返回给前端弹窗让用户勾选剔除。

## 依赖

```
pip install brisque libsvm-official
```

brisque 还依赖 numpy / scipy / scikit-image / Pillow（统一服务已具备）。
未安装时 `/api/quality/health` 显示 `available: false`，`/api/quality/detect` 返回 HTTP 503。

> numpy>=2 兼容：brisque 0.1.x/0.2.x 在 `scale_features` 里对 object 数组元素调用 `float()`，numpy 2 会报错。
> `quality_core.py` 已内置 shim（把特征元素归一为标量），无需手动处理。

## 接口

### GET /api/quality/health

```json
{
  "success": true, "status": "ok", "service": "image-quality",
  "available": true, "error": null, "threshold": 50.0
}
```

### POST /api/quality/detect

`multipart/form-data`：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 新上传 ZIP（≤8 GB） |
| `threshold` | 否 | 分数阈值 0~100，高于此值判为低质量，默认取服务配置（50） |
| `excludePaths` | 否 | JSON 字符串数组，重复检测阶段已决定剔除的路径，评分时跳过 |

响应（HTTP 200）：

```json
{
  "success": true,
  "totalScanned": 100,
  "threshold": 50.0,
  "lowCount": 2,
  "lowQualityPaths": ["blur.jpg", "noisy.jpg"],
  "images": [
    { "path": "blur.jpg", "score": 94.75, "thumb": "data:image/jpeg;base64,..." }
  ],
  "failures": [],
  "elapsedMs": 1409
}
```

| 字段 | 说明 |
| --- | --- |
| `totalScanned` | 实际参与评分的图片数（不含 excludePaths） |
| `lowQualityPaths` | 低质量图片相对路径（分数从高到低），前端默认全选 |
| `images[].score` | BRISQUE 分数（越高越差） |
| `images[].thumb` | 缩略图 data URL |
| `failures` | 单张评分失败明细（最多 50 条） |

## 导入流程中的位置

```
选 ZIP → 重复检测（/api/dedup/detect）→ 重复弹窗勾选
       → 质量筛选（/api/quality/detect，传入已剔除路径）→ 质量弹窗勾选
       → 确认导入（排除两阶段勾选的图片）
```
