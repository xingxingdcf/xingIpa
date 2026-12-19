# xingIpa

xing 收集的 iOS 侧载工具软件源，兼容 **SideStore / AltStore / LiveContainer / Feather**。

## 添加源

把下面这个地址粘贴到客户端的 Sources / 软件源里：

```
https://raw.githubusercontent.com/xingxingdcf/xingIpa/main/source.json
```

一键添加：

- SideStore：`sidestore://source?url=https://raw.githubusercontent.com/xingxingdcf/xingIpa/main/source.json`
- AltStore：`altstore://source?url=https://raw.githubusercontent.com/xingxingdcf/xingIpa/main/source.json`

## 收录

| 应用 | 上游仓库 | 说明 |
| --- | --- | --- |
| LiveContainer | LiveContainer/LiveContainer | 跟踪 nightly（官方建议）；与内置 SideStore 版包名相同，源里只能放一个，保留单独版 |
| StikDebug | StikDebug/StikDebug | JIT 开启器 |
| Henge | Leviidev/Henge | iPhone / iPad 上跑 macOS |
| S2Arm | jhaizhou-ops/S2Arm | Switch 游戏通用壳，只跟踪正式版 |
| Coda | Wow-CaiCai/Coda | 聚合多平台的音乐播放器，只取 iOS IPA |
| SideKite | zhosix/sidekite | iOS 本机签名与应用管理工具 |
| Aidoku | Aidoku/Aidoku | 开源漫画阅读器，只跟踪正式版 |

暂未收录：Seal（没有正式 Release，只有 Actions 构建产物，没有 IPA 直链）、
NX2Apple（发布的是电脑端构建器，没有现成 iOS IPA）。

## 怎么更新

每 **12 小时（北京时间 0 点和 12 点）** GitHub Actions 自动跑 `scripts/update_source.py`：
去每个上游仓库的官方 Release 拉最新 IPA，包名、版本、构建号、最低系统、
隐私权限和 entitlements 都从 IPA 本身读取，再生成 `source.json`。
IPA 下载直链始终指向官方发布，本仓库不重新打包、不托管 IPA。

## 怎么加新应用 / 改名字头像

改 `config.json`：

- 加应用：在 `apps` 里加一段，填上游 `repo` 和 IPA 文件名的 `assetPattern`
  正则，中文简介写好即可，版本数据会自动同步。
- 改源名字 / 简介 / 主题色：改 `source` 段。
- 换头像：替换 `icon.b64`（PNG 的 base64 文本），或直接上传 `icon.png`
  并删掉 `icon.b64`。

提交后 Actions 会自动重新生成 `source.json`，也可以在 Actions 页手动
Run workflow 立刻更新。
