<h1 align="center">项目停止维护公告</h1>

<p align="center"><strong>停止更新日期：2026 年 12 月 25 日</strong></p>

> 项目由独立开发者维护。随着游戏版本与反作弊机制持续更新，单次适配所需的时间、测试与风险成本不断上升；同时，2026 年 12 月 24 日的采集记录中出现了与读取本地第三方程序文件有关的现象，我已将脱敏采集结果与协议条款对照整理为[技术报告](https://github.com/WeskNissenFOX/petitplanet-resource-map/releases/tag/stop-maintenance-2026-12-25)。基于维护成本与该现象带来的风险考量，项目维护者决定停止本项目的后续更新与维护。
>
> 开源仓库继续开放，供学习与研究；不再发布新的安装包或删减源码包。既有 Release 附件及历史更新记录仅作归档保留，不再提供维护支持。
>
> 在当前反作弊环境下，使用第三方工具存在高风险，无论视觉、图色、读取或宏功能。请各位玩家珍惜个人账号，遵守游戏协议。
>
> 已使用、正在使用或继续使用本项目的用户，应自行评估并承担相关风险；由此产生的一切损失与法律责任，项目维护者不承担责任。

# 星布谷地资源地图（已停止维护）

[![Stars](https://img.shields.io/github/stars/WeskNissenFOX/petitplanet-resource-map?style=flat-square&label=Stars&color=blue)](https://github.com/WeskNissenFOX/petitplanet-resource-map/stargazers)
[![Forks](https://img.shields.io/github/forks/WeskNissenFOX/petitplanet-resource-map?style=flat-square&label=Forks)](https://github.com/WeskNissenFOX/petitplanet-resource-map/forks)
[![Issues](https://img.shields.io/github/issues/WeskNissenFOX/petitplanet-resource-map?style=flat-square&label=Issues)](https://github.com/WeskNissenFOX/petitplanet-resource-map/issues)
[![Last commit](https://img.shields.io/github/last-commit/WeskNissenFOX/petitplanet-resource-map/main?style=flat-square&label=Last%20commit)](https://github.com/WeskNissenFOX/petitplanet-resource-map/commits/main)
[![License](https://img.shields.io/badge/License-PolyForm_Noncommercial_1.0.0-blue?style=flat-square)](https://github.com/WeskNissenFOX/petitplanet-resource-map/blob/main/LICENSE)

一个本地运行的星布谷地资源地图：通过 Windows PSS 外部快照读取当前游戏世界，在浏览器里查看地形、3D 模型、植被、矿石、建筑、家具、玩家和其他实体。**不注入 DLL、不写游戏内存、不修改游戏文件。**

本项目为独立工具，与游戏官方无关联。免费、开源，禁止任何形式的付费售卖或商业分发。

## 项目状态

- 本项目已停止后续更新与其他维护。
- 不再发布新的安装包或删减源码包。
- 既有 Release 附件及更新记录仅作历史归档保留，不再提供维护支持。
- 仓库继续开放，供学习研究；不再保证可构建、可运行或适配后续游戏版本。

## 历史更新公告

历代版本的更新公告、修复说明与 Release 记录在 [GitHub Releases](https://github.com/WeskNissenFOX/petitplanet-resource-map/releases) 中继续保留，不因停止维护而删除。历史附件仅作归档留存。

## 重要风险提示

本工具通过 Windows PSS 创建游戏进程的内存快照，并读取、解析其中的游戏内部数据，非纯视觉识别或模拟输入工具。

虽然本工具不注入 DLL、不主动写入游戏内存、不修改游戏文件，但仍可能违反游戏用户协议或触发反作弊机制，存在账号封禁风险。目前无法保证使用安全性。

> **第三方自动化工具风险提示（2026 年 12 月 24 日）**：MaaPetit 项目部分用户，与其它自动化项目，因游戏官方对自动化脚本工具的处理而收到警告邮件，与本项目工具无关。但使用前仍需注意，在游玩时使用由第三方开发的软件会对您的账号安全带来风险和影响，请您自行分辨风险。

## 网络行为与隐私说明

- 本软件只在本地 `127.0.0.1` 提供地图页面和接口，不上传遥测数据，不批量扫描其他进程，也不收集或上传其他进程的代码、结构或特征信息。
- 启动器只在检查更新时读取固定地址中的 `update.json` 或版本信息：GitHub、jsDelivr、`raw.githubusercontent.com`，以及本项目私有的更新域名。
- `840746612.xyz` 与 `dl.840746612.xyz` **仅用于云更新通知**：域名由项目作者私人持有，更新清单托管/代理在 Cloudflare 上，目的是让国内用户在无法直连 GitHub 时也能拉取更新信息。该域名只提供更新元数据，不代理 ZIP 下载，也不接收或上传用户本地数据。
- 游戏进程识别仅用于 `PetitPlanet` 的本地 PSS 快照；本软件不会批量枚举或分析其他进程。

## v1.1.2 更新摘要

- 渲染器与地形 GPU 渲染持续优化
- 29 种路面支持与连接规则进一步修复
- 合并 #9–#14 修复：材质缓存、图鉴账号隔离、鱼影分组、鱼类图标布局、WebGL 回退、抓取错误分类
- 鱼类图标按原生位置固定显示，仅在完全堆叠时做半个图标的分离
- 启动器与页面版本更新到 v1.1.2

历史更新记录见 Releases 页面。

## 功能概览

- 3D 模型与 WebGL 地形渲染，支持全岛自由透视视角
- 独立平面视角
- 29 种路面材质、边缘连接和地砖接缝处理
- 作物/土坑深色土壤材质
- 生物、资源、建筑、家具、玩家和 NPC 图标/模型显示
- 品质、星级、图鉴、炫彩和描边筛选，以及图标大小调整
- 昼夜主题切换
- 单次抓取、持续抓取、抓取状态和诊断工具
- 塔法营地按中心广场模型渲染，且不可选中
- 本地缓存和资源占用优化

## 停止维护时的已知问题

- 部分平湖/河格在特殊高差处仍可能显示竖直水面；相关水面修复已回退，项目已停止维护，该问题未修复。
- 未放置 `icons/` 时，部分原生图标不可用，将回退到矢量图形或空图标。
- 游戏更新后部分字段、资源名或图标映射可能失效；项目已停止维护，不再适配后续游戏版本。
- 本工具不保证所有游戏版本都可用，请先查看风险提示。

## 授权与素材

- 代码采用 **PolyForm Noncommercial 1.0.0**，详见 [LICENSE](LICENSE)。
- 免费、开源，禁止任何形式的付费售卖或商业分发。
- 本次完整包包含 269 个模型：257 个参考站派生模型**全部经过修改**（配色、球体细分、圆柱/圆锥段数等），另有 12 个项目自制模型；不包含 `models-3d-reference.json`。
- 游戏图标、地形、地图布局和实体数据归游戏及其权利人所有，不在代码许可证范围内；本包不提供游戏图标。
- 详细来源与第三方说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 历史开发说明

旧 v1.0.3 时期的开发笔记与实验记录已归档到 [docs/README_legacy_v1.0.3.md](docs/README_legacy_v1.0.3.md)，不再作为当前版本的主要说明。

## 免责声明

本工具由第三方（非官方）制作，使用 Windows 系统级服务 PSS 快照读取克隆进程数据，可能违反游戏用户协议或触发反作弊机制，无法完全保证安全性和游戏账号权益。若继续使用，视作你已理解并自行承担相关风险。

若使用本工具获取实际利益，视作违反项目开源协议中的“禁止任何盈利及商用行为”，属于个人行为，由使用者自行承担一切责任与后果。
