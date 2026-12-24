# 见微 · AI 营销工作台

**当前版本 v0.6.0**　[一次性验收清单](docs/v0.6.0一次性验收.md) · [试点部署](docs/试点部署.md) · [开源组件](docs/开源组件.md) · [Windows 完整包](https://github.com/ashaw36/marketing-ai/releases/tag/v0.6.0)

新版增加商机分组复核、脱敏话术、可重开的视频工程、对标分析、抖音发布、分群回访、通话转写、渠道成本、数字人口播管理、知识权限与 OCR、招聘与法务复核、品牌提及跟踪。正式使用外部接口前请按清单完成真实授权和验收。

完整包解压后，双击「启动验收.cmd」进入 8766 独立验收空间，或双击「启动见微.cmd」打开 8765 正式工作台。新版下载脚本和校验值在相应的发布页。下方 v0.1.0 链接仅用于历史版本。

在一台 Windows 电脑上完成营销文案创作、竖屏视频制作、线索管理、网站咨询接待和销售跟进。适合单家企业内部试用，支持管理员和销售成员协作。

**[下载历史版 v0.1.0 Windows x64](https://github.com/ashaw36/marketing-ai/releases/download/v0.1.0/Download-Jianwei.cmd)** · [全部发布文件](https://github.com/ashaw36/marketing-ai/releases/tag/v0.1.0) · [操作手册](使用说明.md) · [示例视频](示例/咖啡店试饮.mp4)

![见微 AI 营销工作台，展示团队线索、销售任务与内容制作入口](示例/工作台.png)

## 历史发行包 v0.1.0 使用方法

1. 将 [Download-Jianwei.cmd](https://github.com/ashaw36/marketing-ai/releases/download/v0.1.0/Download-Jianwei.cmd) 保存到一个空文件夹。建议磁盘至少剩余 12 GB，供下载、合并、解压和试用。
2. 双击该文件。它会从本仓库下载 13 个分卷，逐个校验，合并为 `Jianwei-Windows-x64.zip` 并核对整包 SHA-256。下载量约 2.58 GB，中断后可再次运行。[查看下载脚本](Download-Jianwei.cmd)
3. 将 ZIP 完整解压到新的可写目录，打开 `Jianwei` 文件夹，双击 **启动见微.cmd**。在 [本机工作台](http://127.0.0.1:8765/) 创建企业和首个管理员。系统没有预设密码。
4. 试用时可导入 [示例线索](示例/示例线索.csv)，给客户建立跟进任务。也可以添加一条「公开客服」资料，打开 [访客咨询页](http://127.0.0.1:8765/chat) 体验问答与人工接待。具体步骤见 [使用说明](使用说明.md)。

**手动下载**可前往 [v0.1.0 发布页](https://github.com/ashaw36/marketing-ai/releases/tag/v0.1.0)，把 `.001` 至 `.013` 放在同一目录，保持原文件名。用 7-Zip 打开 `.001` 解压，或将下载脚本放在同一目录运行，离线校验并合并。各卷和完整 ZIP 的校验值见 [SHA256SUMS.txt](SHA256SUMS.txt)。

## 功能范围

| 模块 | 可以直接试用的功能 |
| --- | --- |
| 内容与视频 | 撰写脚本、口播、分镜和平台文案，生成图卡、录制或合成中文旁白、叠加字幕并导出 MP4 |
| 获客与销售 | 导入表格和评论，按关键词筛选、去重、分配线索，记录销售阶段、跟进历史及待办 |
| 知识与客服 | 导入企业文档、检索资料、生成销售回复草稿、网站接待、人工接手、咨询转线索 |
| 发布与触达 | 多账号任务、定时、审核、手动登记、网关提交、回执及退订处理 |
| 人事与法务 | 岗位说明、简历与岗位比对、面试问题、合同审查及咨询草稿，需人工复核 |

完整包包含 Python、FFmpeg、llama.cpp 和 Qwen3-4B 本地模型。初次生成文案可能需要几分钟。高德查询需配置密钥，企业及社媒数据、外呼、短信、平台发布、数字人渲染需另外接入已授权的服务。该版本仅完成本机试用验收，公开部署前请阅读 [部署与验收](部署与验收.md) 和 [渠道对接](渠道对接.md)。

## 从源码运行

Git 仓库含前后端源码、测试、示例和文档。为减小克隆体积，Windows 运行环境、模型权重和模型运行器随 Releases 分发。使用 Python 3.14 可在 Windows PowerShell 运行以下命令。

```powershell
git clone https://github.com/ashaw36/marketing-ai.git
Set-Location marketing-ai
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 launch.py
```

没有配置大模型时，应用可使用本地检索和规则模板。要启用本地推理，可从同版本完整包复制 `models` 和 `llama` 到仓库根目录。其他模型服务及渠道配置见 [.env.example](.env.example)。

在项目根目录运行自动化测试。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -p "test_*.py"
```

本机数据默认保存在 `data`，备份与迁移请参照 [备份与恢复](备份与恢复.md)。请勿将真实客户数据、密钥、备份或私密材料提交到公开仓库。
