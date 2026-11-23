# YOLO 流水线 Kafka 事件通道（Java 侧）

对应参考实现（`D:\projects\algorithm\algorithm`）`config.yaml` 的 `kafka` 段与
`app/src/kafka_manager.py`，在 Java 后端补齐了 producer/consumer。默认关闭，不影响现有
同步 `Java -> python yolo_train.py / yolo_infer.py` 链路。

## 1. 开关与配置

`application.yml`：

```yaml
algorithm:
  kafka:
    enabled: ${YOLO_KAFKA_ENABLED:false}
    host: ${YOLO_KAFKA_HOST:127.0.0.1}
    port: ${YOLO_KAFKA_PORT:9092}
    group-id: ${YOLO_KAFKA_GROUP_ID:machine-vision-yolo}
    heart-speed: ${YOLO_KAFKA_HEART_SPEED:10}          # 秒
    heart-check-topic: ${YOLO_KAFKA_HEART_CHECK_TOPIC:heartCheck}
    heart-check-key: ${YOLO_KAFKA_HEART_CHECK_KEY:heartCheckKey}
    analysis-topic: ${YOLO_KAFKA_ANALYSIS_TOPIC:analysis}
    analysis-key: ${YOLO_KAFKA_ANALYSIS_KEY:analysisKey}
    train-topic: ${YOLO_KAFKA_TRAIN_TOPIC:train}
    train-key: ${YOLO_KAFKA_TRAIN_KEY:trainKey}
    save-media-topic: ${YOLO_KAFKA_SAVE_MEDIA_TOPIC:saveMedia}
    save-media-key: ${YOLO_KAFKA_SAVE_MEDIA_KEY:saveMediaKey}
    save-media-success-topic: ${YOLO_KAFKA_SAVE_MEDIA_SUCCESS_TOPIC:saveMediaSuccess}
    save-media-success-key: ${YOLO_KAFKA_SAVE_MEDIA_SUCCESS_KEY:saveMediaSuccessKey}
    media-storage-path: ${YOLO_MEDIA_STORAGE_PATH:./data/algorithm-media}
    publish-media-requests: ${YOLO_KAFKA_PUBLISH_MEDIA:false}
```

- `enabled=false`：不创建任何 Kafka 连接，所有发布方法静默降级。
- `enabled=true`：自动创建上述 5 个 topic（1 分区 1 副本），启动心跳线程与 3 个消费者。
- 消息体统一为 UTF-8 JSON 字符串，key 使用各 topic 的 `*Key`（与参考实现一致）。

## 2. 主题与消息

### heartCheck（Java -> 平台）

每 `heart-speed` 秒：

```json
{ "timestamp": 1763270400000, "data": [], "active": true, "reboot": false, "source": "java" }
```

### analysis（Java -> 平台）

`YoloAlgorithmRuntimeServiceImpl.infer` 完成 `yolo_infer.py` 推理后发布：

```json
{
  "timestamp": 1763270400000,
  "width": 1280, "height": 720,
  "mode": "INFERENCE", "source": "java",
  "data": [{
    "modelId": 1999453161454178304,
    "modelName": "工服识别",
    "pose": false,
    "boxes": [{
      "labelId": 10, "name": "police-hei", "className": "police-hei",
      "confidence": 0.9, "threshold": 0.9,
      "centerX": 0.5, "centerY": 0.5, "boxWidth": 0.16, "boxHeight": 0.28,
      "left": 540.0, "top": 260.0, "right": 740.0, "bottom": 460.0
    }]
  }]
}
```

`publish-media-requests=true` 时，还会向 `saveMedia` 追加原始帧保存请求（≤5 MB 时）。

### train（双向）

Java 发布训练生命周期与数据集交付（`source=java`，消费者据此过滤自产消息）：

```json
{ "cmd": "start", "code": "1999453161454178304", "modelId": 1999453161454178304,
  "message": "模型训练任务已提交", "timestamp": 1763270400000, "source": "java" }
```

```json
{ "cmd": "dataset", "code": "...", "modelId": "...", "datasetId": 12,
  "dataPath": "D:/.../data.yaml", "datasetPath": "D:/.../dataset",
  "labelIds": [10, 11], "classNames": ["police-hei", "worker"],
  "imageCount": 320, "success": true, "source": "java" }
```

状态上报（PENDING/RUNNING/COMPLETED/FAILED，进度与权重路径）：

```json
{ "code": "...", "modelId": "...", "status": "RUNNING",
  "progress": 42, "epoch": 42, "epochs": 100,
  "message": "训练中：42/100 epochs", "timestamp": 1763270400000, "source": "java" }
```

Java 消费 `train` 主题（忽略 `source=java`）：

- `{"cmd":"start","code":"<modelId>"}`：调用 `startTraining`；
- `{"cmd":"stop","code":"<modelId>"}`：终止 Python 训练进程并标记失败；
- `{"cmd":"status","code":"<modelId>"}`：回发当前训练状态；
- 无 `cmd` 且带 `status/progress/message/modelPath`：视为 Python 训练状态，回写
  `yolo_algorithm_model`（trainingStatus/trainingProgress/trainingMessage/weightsPath）。

### saveMedia（-> Java）

```json
{ "type": "img", "id": "camera-1-1763270400", "cameraId": "1",
  "filename": "snap.jpg", "mediaType": "image/jpeg", "base64": "..." }
```

- `type=img`：Base64 落盘到 `media-storage-path/img/yyyyMMdd/<filename>`；
- `type=video`：确认 `path` 文件存在；
- 处理结果发布到 `saveMediaSuccess`。

### saveMediaSuccess（Java -> 平台）

```json
{ "type": "img", "id": "camera-1-1763270400",
  "path": "D:/.../data/algorithm-media/img/20261116/snap.jpg",
  "success": true, "timestamp": 1763270400000, "source": "java" }
```

## 3. 代码位置

| 文件 | 职责 |
| --- | --- |
| `config/YoloKafkaProperties.java` | `algorithm.kafka` 配置，topic/key 默认值对齐参考实现 |
| `config/YoloKafkaConfiguration.java` | Producer/Consumer/ContainerFactory/KafkaAdmin/NewTopic（仅 enabled 时生效） |
| `config/YoloKafkaHeartbeat.java` | heartCheck 定时上报 |
| `service/YoloKafkaPublisher.java` | 统一 JSON 发布与失败降级 |
| `listener/YoloKafkaListener.java` | train / saveMedia / saveMediaSuccess 消费 |
| `service/impl/YoloAlgorithmRuntimeServiceImpl.java` | 推理完成后发布 analysis（+可选 saveMedia） |
| `service/impl/YoloAlgorithmTrainingServiceImpl.java` | 训练 start/stop/dataset/status 事件发布 |
