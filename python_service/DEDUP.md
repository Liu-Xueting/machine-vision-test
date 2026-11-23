# 数据集图片重复检测接口

基于 [visualdedup](https://pypi.org/project/visualdedup/) 实现，集成在统一 Python 服务中，供 Java 后端在导入数据集前调用。

## 依赖

```
pip install visualdedup>=0.2.0
```

未安装时 `/api/dedup/health` 显示 `available: false`，`/api/dedup/detect` 返回 HTTP 503。

## 接口

### GET /api/dedup/health

```json
{
  "success": true, "status": "ok", "service": "dataset-dedup",
  "available": true, "error": null,
  "hashType": "phash", "threshold": 8, "indexType": "multi_index"
}
```

### POST /api/dedup/detect

`multipart/form-data`：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 新上传 ZIP（≤8 GB） |
| `oldFile` | 否 | 旧数据集 ZIP（仅含图片，用于跨数据集对比）；不传则只检测新 ZIP 内部重复 |
| `hashType` | 否 | `phash`/`dhash`/`ahash`/`whash`/`exact`，默认 `phash` |
| `threshold` | 否 | 汉明距离阈值 0~64，默认 8 |
| `indexType` | 否 | `multi_index`/`bktree`，默认 `multi_index` |

响应（HTTP 200）：

```json
{
  "success": true,
  "totalNew": 6,
  "totalOld": 2,
  "duplicateCount": 3,
  "groups": [
    {
      "groupId": "cluster_0001",
      "matchType": "old_dataset",
      "keeperPath": "a.jpg",
      "keeperSource": "old",
      "reason": "Best Quality: ...",
      "duplicates": [
        { "path": "a_copy.jpg", "matchedWith": "a.jpg", "matchType": "exact", "distance": 0, "reason": "..." }
      ]
    }
  ],
  "discardPaths": ["a_copy.jpg", "b_copy.jpg"],
  "hashType": "phash", "threshold": 8, "indexType": "multi_index",
  "elapsedMs": 80
}
```

| 字段 | 说明 |
| --- | --- |
| `matchType`（组） | `old_dataset`（与旧数据集重复）/ `within_upload`（新 ZIP 内部重复） |
| `keeperSource` | `old`（保留旧数据集图）/ `new`（保留新上传图） |
| `keeperPath` | 建议保留的图片相对路径 |
| `duplicates[].path` | 建议删除的图片在新 ZIP 内的相对路径 |
| `discardPaths` | 所有建议删除路径的汇总（前端默认全选） |

## 去重规则

- 旧数据集与新 ZIP 一起扫描聚类（visualdedup 同时用 SHA-256 精确匹配和感知哈希近似匹配）。
- **含旧图的重复组**：keeper 一定是旧数据集图片，组内所有新图都进删除候选 → 避免覆盖已有数据。
- **仅含新图的重复组**：采用 visualdedup 的质量优先 keeper，其余进删除候选。
- 删除候选仅作为建议返回，最终由用户在前端弹窗勾选，确认后 Java 在导入时从新 ZIP 中剔除勾选的图片。
