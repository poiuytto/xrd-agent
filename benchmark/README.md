# Window robustness benchmark

将不同窗口位置、尺寸、DPI、屏幕和遮挡条件编码为 scenario，运行结果应统计 frame 定位、过期动作拒绝、安全停机和后置条件命中率。生产 run 的失败 artifact 可以复制到 replay 数据集，但不直接改变控制策略。
