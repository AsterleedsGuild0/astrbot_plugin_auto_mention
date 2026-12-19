# 更新日志

## 1.0.2 (2026-12-19)

### 🐛 Bug 修复

- 帮助卡片按权限分组并对齐用途与完整命令 @azmiao

### 🧹 日常维护

- 更新 CHANGELOG @github-actions[bot]

## 1.0.1 (2026-12-19)

### 🐛 Bug 修复

- 统一使用 AstrBot 日志接口并更新至 v1.0.1 @azmiao

### 🧹 日常维护

- 更新 CHANGELOG @github-actions[bot]

## 1.0.0 (2026-12-19)

### ✨ 新功能

- 卡片支持离线渲染 Twemoji 彩色表情和组合表情 @azmiao
- 管理页优先显示已绑定的机器人和群聊 @azmiao
- 完善群命令和管理页并内置召集图标与中文字体 @azmiao
- 注册 AstrBot 插件并提供任务与定时管理页面 @azmiao
- 接入多账号群命令、召集冷却与定时调度 @azmiao
- 建立群任务存储、名单校验与卡片渲染 @azmiao

### 🐛 Bug 修复

- 避免 Windows 下卡片字体占用阻止插件更新 @azmiao
- 群命令支持前缀后空格和直接 @机器人 唤醒 @azmiao
- 召集时在相邻的 @ 之间加一个空格 @azmiao
- 取消选图时保留任务草稿并统一管理页控件与日志样式 @azmiao
- 将 AstrBot 管理页菜单标题设为自动艾特助手 @azmiao
- 隔离损坏群数据并完善定时索引、回复降级和发送审计 @azmiao
- 核验群归属和离线名单并隔离各群调度 @azmiao

### 📚 文档

- 更新管理页预览图和变更记录 @azmiao
- 改写用户指南并随安装包提供召集卡片与管理页预览 @azmiao
- 更新开发状态与插件使用说明 @azmiao
- 确认自动艾特助手产品方案与开发约定 @azmiao

### 🧪 测试

- 补齐跨周调度与命令回归并稳定群目录顺序 @azmiao
- 覆盖群消息过滤、名单权限和调度防重 @azmiao

### ⚙️ 持续集成

- 升级 checkout 以支持 SHA-256 仓库 @azmiao
- 自动测试打包并生成发布日志，补充 VS Code 启动项 @azmiao

### 其他变更

- 将插件与管理页版本同步至 v1.0.0 @azmiao
- Initial commit @azmiao
