<h1 align="center">
  <img src="app/resource/images/logo.png" width="36" align="middle" alt=""> Seraphine
</h1>

<p align="center">
  适用于 Windows 和 macOS 的英雄联盟助手<br>
  <a href="https://github.com/Ezeki3lRchy/Seraphine/releases/latest"><b>下载安装包</b></a> ·
  <a href="#直接使用打包好的程序">快速上手</a> ·
  <a href="readme.md">English</a>
</p>

<div align="center">

  [![License](https://img.shields.io/github/license/Ezeki3lRchy/Seraphine?style=flat&label=License)](https://github.com/Ezeki3lRchy/Seraphine/blob/main/LICENSE)
  [![Forks](https://img.shields.io/github/forks/Ezeki3lRchy/Seraphine?style=flat&label=Forks)](https://github.com/Ezeki3lRchy/Seraphine/forks)
  [![Stars](https://img.shields.io/github/stars/Ezeki3lRchy/Seraphine?style=flat&label=Stars)](https://github.com/Ezeki3lRchy/Seraphine/stargazers)
  [![Release](https://img.shields.io/github/v/release/Ezeki3lRchy/Seraphine?style=flat&label=Release)](https://github.com/Ezeki3lRchy/Seraphine/releases/latest)

</div>

<p align="center">
  <a href="docs/screenshots/hero.zh-CN.png"><img src="docs/screenshots/hero.zh-CN.png" alt="双方经济差走势、十名英雄的装备价值排行和五名队友的近期战绩"></a><br>
  <b>对局信息</b> · 示例数据 · 点击任意图片可放大
</p>

<table>
  <tr>
    <td width="52%" align="center">
      <a href="docs/screenshots/match-history.zh-CN.png"><img src="docs/screenshots/match-history.zh-CN.png" alt="生涯页的战绩筛选和近期对局，每局显示击杀、死亡、助攻、出装、评分和双方阵容"></a><br>
      <b>生涯战绩</b>
    </td>
    <td width="48%" align="center" rowspan="2">
      <a href="docs/screenshots/runes.zh-CN.png"><img src="docs/screenshots/runes.zh-CN.png" alt="英雄对线克制关系、推荐符文页和所选方案的完整符文树"></a><br>
      <b>OP.GG 符文</b>
    </td>
  </tr>
  <tr>
    <td align="center">
      <a href="docs/screenshots/clips.zh-CN.png"><img src="docs/screenshots/clips.zh-CN.png" alt="媒体库中的片段标签和起止时间，可按英雄、胜负和游戏模式筛选"></a><br>
      <b>录像片段</b>
    </td>
  </tr>
</table>

本项目是 [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) 的跨平台分支，采用 PySide6，提供 Windows 和 macOS 原生安装包。
各版本的具体改动见[更新说明](document/notice.md)。

## 亮点速览 ✨
- 🎮 **选英雄全自动**：找到对局自动接受，进入 BP 自动选 / 禁英雄，自动接受换英雄请求。
- **单双排对局信息**会在英雄选择阶段显示已识别的队友，即使开启了主播模式也可查看。
  对手信息在游戏加载时显示。
- 📊 **所有对局自动查战绩**：匹配、灵活组排、大乱斗和自定义对局都是同样的玩家卡片，同大区召唤师战绩随手查，客户端关闭时还能查询非国服玩家。
- 🧠 **OP.GG 一键符文出装**：自动显示英雄排行、出装与加点，一键写入符文；大乱斗选人时把鼠标停在队友头像上可查看英雄 Buff。
- ⏱️ **对局内面板**包括显示双方经济走势和全场装备价值排行的悬浮窗，以及冷却账本。
  点击冷却账本中的敌方技能、召唤师技能（包括海克斯闪现）或装备，即可开始计时。
  两个悬浮窗默认关闭。
- **生涯**展示对局评分、可获取的平均段位、本赛季的玩法风格和各英雄的战绩。
- **录制与复盘**支持[关联 OBS](#将-obs-录像关联到对局) 或[打开已有录像](#复盘录像)，方便写笔记、收藏画面和保存片段。
- **游戏设置**让你在[开局前修改](#修改游戏内设置)快捷键、快捷施法、镜头、界面、声音和视频，还能锁定设置，或保存多份随时切换。
- **切换账号**（Windows）[点一下](#切换账号)就能登录你的另一个 Riot 账号并打开英雄联盟。
- 🍏 **原生 macOS / Apple Silicon**：`.dmg` 拖入即用，应用内一键「更新并重启」，全程无需任何 Windows 环境。

## 快速上手 🤗

### 直接使用打包好的程序
进入 [**最新发布页**](https://github.com/Ezeki3lRchy/Seraphine/releases/latest)，在 Assets 中下载对应平台的安装包：

| 平台 | 安装包 | 使用方式 |
|------|--------|----------|
| **Windows** | `Seraphine.7z` | 解压到任意文件夹，双击运行 `Seraphine.exe` |
| **macOS** | `Seraphine.dmg` | 打开 `.dmg`，将 `Seraphine.app` 拖入 `Applications` |

> **macOS 首次启动**：当前 `.app` 为 **未签名**构建，Gatekeeper 会在下载后将其隔离。首次运行前在终端执行一次以解除隔离即可：
> ```shell
> xattr -cr /Applications/Seraphine.app
> ```
> 之后正常双击启动；后续版本可直接在应用内「更新并重启」。

> **构建未做代码签名。** 在 Windows 上，SmartScreen 或杀毒软件可能对 `Seraphine.exe` 给出警告（无法识别的发布者），对未签名的构建来说这是正常现象。应用内更新器信任本仓库的 GitHub Releases（通过 HTTPS 读取），并校验 GitHub 为所下载文件给出的 SHA-256 摘要。这能防范下载损坏或被篡改，但不能防范仓库或发布本身被攻陷。

### 或从源码运行
适用于 Windows、macOS 和 Linux。
当前依赖要求 **Python 3.11 或更高版本**。
正式版使用 Python 3.12 构建。

```shell
git clone https://github.com/Ezeki3lRchy/Seraphine.git
cd Seraphine
```

创建并激活虚拟环境（任选 `venv` 或 `conda`）：
```shell
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
```

安装依赖并运行：
```shell
pip install -r requirements.txt
python main.py
```

> `python main.py --version` 可在不启动客户端的情况下打印版本号，用于冒烟测试。完整功能需要登录中的英雄联盟客户端（LCU）；国服战绩还额外依赖 CN 客户端会话（SGP token）。
> 客户端关闭时，仍可在「生涯」页查看非国服玩家，数据来自 OP.GG。

### 连接英雄联盟客户端

可以自行打开英雄联盟客户端，也可以在等待连接的页面选择安装目录，点击「启动客户端」。
Windows 支持 Riot 和腾讯两种安装方式。
如果 Riot 客户端提示你启动游戏，请点击「开始游戏」。
如果找不到启动器或打开了错误的客户端，请检查「设置 → 通用 → 客户端路径」。
在 macOS 上，选择 `League of Legends.app` 应用包。

### 切换账号

在 Windows 上，「启动页 → 我的账号」可以保存你自己的 Riot 账号，点一下就能切换。
这个功能通过 Riot Client 登录，因此不支持腾讯运营的服务器。

1. 点击「添加账号 → 输入账号和密码」；也可以先在 Riot Client 里自己登录并勾选“保持登录状态”，再选择「添加当前已登录的账号」。
2. 点击账号右边的「登录」。
   Seraphine 会先检查客户端。如果所选账号已经登录，就直接打开英雄联盟，无需重启 Riot Client。
   如果要切换账号，Seraphine 会关闭原客户端，再用所选账号启动 Riot Client。
   账号行会显示当前步骤。确认账号的同时，Seraphine 会等待 Riot Client 自动打开英雄联盟。

第一次登录时，Seraphine 会把账号和密码填进 Riot Client 的登录页，并勾选“保持登录状态”。
之后直接恢复保存的登录状态，只有 Riot 让它失效时才会再用到密码。
如果 Riot Client 显示图片验证或要求输入验证码，请在那里完成，Seraphine 会等你。
如果 Riot Client 迟迟无法确认之前登录过的账号，Seraphine 会提示你，并停止发送启动请求。Riot Client 可能已经自行打开英雄联盟，请在开始游戏前核对账号。
用「添加当前已登录的账号」添加的账号，Seraphine 没有它的密码：Riot Client 要求登录时请自己登录，或者在这一行的菜单里用「修改账号或密码」补上。
切换时，当前登录的账号会退出；只有它在列表里，Seraphine 才会保存它的登录状态。
选英雄和对局期间不会切换。

账号、密码和登录状态都由 Windows 加密，只有这台电脑上你的 Windows 用户能解开，把配置目录复制到别的电脑也用不了。
和浏览器里保存的密码一样，在你的 Windows 用户下运行的其他程序仍有可能解开它们。
「从列表中移除」会删除该账号的全部这些数据。

Riot Client 会给每个账号换上各自的游戏设置；想让所有账号使用同一套，请[锁定游戏设置](#修改游戏内设置)。

### 选择界面语言

首次使用 Seraphine 时，界面默认为英文，更新时会保留已保存的语言设置。
在 **Settings → Personalization → Language**（设置 → 个性化 → 语言）中选择 **English**、**简体中文**、**日本語**、**한국어** 或 **Français**，然后退出 Seraphine 再重新启动。
如果关闭按钮只是把窗口收到托盘，请在托盘图标的菜单中选择**退出**。
选择「跟随系统设置」后，如果当前系统语言不受支持，界面会显示英文。

英雄名称等由英雄联盟客户端提供的文字可能仍以客户端的语言显示。

### 选择窗口大小

打开 **Settings → Personalization → Window size**（设置 → 个性化 → 窗口大小），选择 **1280 × 720**、**1440 × 810**（默认）、**1600 × 900** 或 **1920 × 1080**。
窗口会立即改变，下次打开 Seraphine 时也使用这个尺寸。
当前屏幕放不下的较大尺寸显示为灰色；如果屏幕连 **1280 × 720** 都放不下，窗口会按屏幕缩小。
把窗口移到较小的屏幕时，它会改用那里放得下的最大尺寸；移回较大的屏幕后，会恢复你选择的尺寸。
窗口不能拖动成其他尺寸，也不能最大化：这四个尺寸都是 16:9，左侧导航栏展开时，16:9 的录像在播放器里没有黑边。
选择 **1280 × 720** 时，收起左侧导航栏后，「对局信息」页才能并排显示一队的五名玩家；更大的尺寸在导航栏展开时就能全部显示。
在 100% 缩放下，战绩行里的玩家名、收藏时间和设置说明使用 14 px 字号。
如果想同时放大文字和按钮，请调整「界面缩放」并重启 Seraphine。

### 卸载 Seraphine 😑
退出 Seraphine 后，删除程序文件夹或应用。
下方配置目录还保存了本地录像索引、笔记、片段的起止时间和你添加的账号。
如果要保留复盘数据，请在删除配置目录前[备份媒体库](#迁移媒体库)。

| 平台 | 配置目录 |
|------|----------|
| Windows | `%AppData%\Seraphine` |
| macOS | `~/Library/Application Support/Seraphine` |
| Linux | `~/.config/Seraphine` |

## 功能一览（持续更新中）🥰
- 战绩查询功能（不支持云顶之弈）
  - 同大区召唤师战绩查询 ✅
  - 客户端关闭时通过 OP.GG 查询非国服玩家 ✅
  - 进入 BP 后自动查队友战绩 ✅
  - 进入游戏后自动查对手战绩 ✅

- 其他辅助功能
  - 自动 B/P
    - 找到对局后自动接受对局 ✅
    - 排到对局时客户端弹到前台后，自动把它收回去 ✅（Windows）
    - 进入英雄选择后自动选择英雄 ✅
    - 进入禁用环节时自动禁用英雄（含自动空 ban）✅
    - 自动接受来自队友的交换英雄 / 楼层请求 ✅

  - 外部数据显示
    - 大乱斗选人时把鼠标停在队友头像上，显示英雄 Buff 信息 ✅
    - 自动显示 OPGG 英雄排行 ✅
    - 自动显示 OPGG 英雄出装加点，一键设置符文 ✅

  - 游戏功能
    - 创建 5v5 自定义训练模式房间 ✅
    - 在「客户端工具 → 房间与观战 → 观战」中观战同大区玩家。
      推荐选择「LCU API」，只有连接的腾讯服务器能提供观战凭据时才可用「命令行」（CMD）。
    - 开局前[修改游戏内设置](#修改游戏内设置) ✅
    - 锁定游戏内设置，让客户端和游戏无法修改 ✅
    - 保存多份设置，导出为文件并重新导入 ✅

  - 客户端功能
    - 退出后自动重新连接 ✅
    - 修复客户端结算时无限加载和缩成一块 ✅（Windows）
    - 热重启客户端 ✅

  - 个性化功能
    - 修改个人主页背景 ✅
    - 修改个人在线状态 ✅
    - 修改个人签名 ✅
    - 修改个人状态卡片中的段位显示 ✅
    - 一键卸下勋章 ✅
    - 一键卸下头像框 ✅

> 部分依赖 Windows 原生窗口句柄的能力（如修复结算界面缩成一块、OPGG 悬浮窗贴靠客户端窗口）在 macOS 上会优雅降级——这些会在后续打磨阶段逐步补齐。

### 查找并复盘对局

在「生涯 → 高级筛选」里，按胜负、位置、使用过的英雄、对方英雄和纯净样本建立最多 8 组条件。
同组条件需全部满足，纳入组之间可以选择满足任意一组或全部组，排除组会去掉匹配的对局。
「查找对局」支持 1 至 100 场目标，最多在 90 秒内从客户端多读取 12 页。
OP.GG 仅搜索已加载的对局。
位置或阵容缺失时，部分场次可能无法判断。

在对局时间线上点击击杀标记或「复盘击杀」，可查看时间、参与者、位置和被击杀者承受及造成的伤害。
同一时间有多次击杀时，可在顶部切换事件。
伤害详情取决于时间线上报的数据，未上报的伤害会与零伤害区分开。

### 配置客户端辅助功能

- 在「自动化 → 大乱斗自动换英雄」中，按偏好排列最多 6 名英雄，然后打开开关。
  初始选择完成后，等待 1 至 10 秒再检查是否有优先级更高且可用的英雄，默认等待 3 秒。
  手动换英雄后，本局不再自动换人。
- 点击左侧「对局信息」下方的 **快捷消息**，侧边栏折叠时点击双气泡图标。
  「悬浮窗 → 游戏聊天 → 快捷消息 → 配置」也能打开同一个编辑器。
  先选择「快捷键功能」，再勾选「启用局内快捷键」并点击「保存」。快捷键默认关闭，默认组合键为 **Ctrl+Shift+F8**。
  - **复制下一条**（默认）支持预设和自定义消息。对局中让游戏窗口保持在前台，按快捷键复制一句，在目标聊天频道粘贴并按回车发送。
  - **一键喊话（实验性）** 用快捷键开关局内面板。每行一句，最多 12 句，每句不超过 240 个 UTF-8 字节，不支持斜杠命令。点击「预览面板」可以试点短句，预览不会发送。
    建议使用无边框或窗口模式，切回游戏后按快捷键打开面板。
    游戏加载时就能打开面板，自定义和人机对局也无需等双方阵容齐全。
    若面板提示「正在识别本局玩家」，等对局开始并确认你是本局玩家后即可点选。
    若有未保存的改动或正在预览，请先点「保存」或「取消」。
    对局中也可以点「保存并在游戏中打开」，在 30 秒内切回游戏即可打开一次面板，快捷键不可用时也能用。
    快捷键暂时不可用时，只要游戏仍在前台，Seraphine 就会重试注册。
    在 Windows 上，面板还会在游戏处于前台时检查已注册的组合键是否按下。
    按住不放只会触发一次。
    在游戏里选好频道，**关闭聊天输入框**，再点面板中的短句。每次手动点击尝试发送一句，面板保持打开。Seraphine 不设固定冷却，也不会自动连发。切出游戏或开启「直播隐私模式」会关闭面板。

    该功能使用模拟键盘输入。聊天框已打开时可能误发草稿，输入期间请勿切换窗口。软件无法读取当前频道、检查草稿或确认送达。macOS 需要辅助功能权限。游戏可能忽略模拟输入，[Riot 的使用规则](https://www.riotgames.com/en/terms-of-service)也限制未经授权的自动化及刷屏。没把握时请用「复制下一条」。
- 在「客户端工具」中查看活动与任务奖励，核对选项后确认领取。
  「好友管理」支持按 Riot ID 或分组搜索，并在移除前逐名核对。
  近期同玩筛选使用最近最多 20 场有阵容记录的对局。
- 「直播隐私模式」隐藏对局信息中的玩家身份和备注，隐藏侧栏、首页账号列表及实时装备价值面板中的玩家身份，并停用好友管理。
  生涯、收藏的玩家、媒体库和游戏本身仍可能显示姓名。
  此选项无法阻止录屏。

## 修改游戏内设置
导航栏中的「游戏设置」列出了平时要进游戏或训练模式才能修改的设置。
设置的名称就是游戏里的名称，并跟随界面语言。

1. 打开一个标签页：「快捷键」「游戏」「镜头」「界面」「声音」或「视频」。
2. 修改需要的设置。
   改过的行会带有彩色标记。
   修改按键时，点击它的按钮，然后按下新的按键，或用鼠标按键点击方框。
   Seraphine 会提示还有哪些设置在用同一个按键。
3. 点击「保存」，或点击「放弃更改」恢复原样。

客户端打开或关闭时都可以修改，但游戏进行中不能保存，因为游戏结束时会写入自己的设置。
客户端打开时，保存的内容也会写入你的账号。
客户端关闭时，只会修改这台电脑上的文件；如果不锁定，下次登录时客户端会恢复账号里的设置。

「锁定设置」会把游戏的设置文件设为只读，让客户端和游戏无法修改它们。
锁定后仍然可以在 Seraphine 中修改设置。
关闭开关即可解锁。

「备份与文件」可以保存多份设置：
- 「保存备份」把当前设置存为一份有名称的备份，点击「使用」即可切换过去。
- 「导出为文件」把设置写入文件，用在另一台电脑上或分享给朋友。
  文件中不包含你的麦克风名称。
- 「导入文件」可以读取导出的文件，也可以读取游戏自己的 `PersistedSettings.json`、`game.cfg` 或 `input.ini`。
  Seraphine 会先检查文件并列出将要更改的内容，由你选择导入哪些部分。
- 「自动备份」在 Seraphine 每次修改游戏文件之前生成。
  点击「还原」会把当时的文件原样放回。

如果游戏的设置文件已损坏，页面只显示你的备份，还原其中一份即可修复。

备份保存在 `config.json` 同目录的 `game_settings/` 中。
如果页面提示没有找到设置文件，请在「设置」中选择客户端所在的文件夹，或先玩一局游戏，让游戏生成这些文件。

## 将 OBS 录像关联到对局

Seraphine 左侧菜单、托盘菜单和「媒体库 → OBS 设置」中都有两个按钮。

- 「启动 OBS」直接打开 OBS。
  在 Windows 上，Seraphine 会自动查找 Steam 版和独立安装的 OBS Studio，无需先打开 Steam。
- 「通过 Steam 启动 OBS」让 Steam 打开库里的 [OBS Studio](https://store.steampowered.com/app/1905180/OBS_Studio/)，方便 Steam 记录使用时长。
  如果已经直接打开了 OBS，请在录制结束后退出 OBS，再点这个按钮。

Windows 上手动选择的程序位置只用于「启动 OBS」。
如果弹出选择窗口，请在 OBS 安装目录的 `bin/64bit` 文件夹里选择 `obs64.exe`。
Seraphine 会在这台电脑上记住你选择的位置。
更换安装位置后，可以在「OBS 设置」中点击「选择 OBS 程序」。
单独启动 OBS 无需开启录像关联或自动录制。

1. 如果从未运行过 OBS，请先启动一次，再完全退出。
2. 在 Seraphine 中打开「媒体库」，点击「OBS 设置」。
   想让 OBS 自动开始和停止录制，勾选「自动录制对局」。
   想继续用原来的热键控制录制，保持不勾选即可。
   如果 WebSocket 服务尚未开启，请完全退出 OBS。
   点击「一键配置 OBS」并确认。
   已完成配置后，修改自动录制或改名选项需要点击「保存并连接」。
3. 用任一按钮打开 OBS，在开始对局前查看 Seraphine 中的连接状态。
   OBS 就绪后，卡片会显示「已连接，等待开始录制。」
   在赛后战绩返回前，请保持两个应用运行。
4. 在 OBS 中打开「设置 → 输出」，检查录制用的「视频编码器」。
   按显卡选择编码器（例如 NVIDIA 显卡选 NVENC），可以减少录制对游戏的影响。
   第一次连上 OBS 时，Seraphine 会提醒你检查这项设置。
   在提醒或 OBS 卡片中点「录制设置提示」可以查看步骤。
5. 打开自己的对局详情，点击对局 ID 旁的「在 Seraphine 中复盘」。
   影片图标仍可用系统默认播放器打开录像，录了多段时可以从菜单中选择。

每次连接时，Seraphine 会从本机 OBS 配置读取 WebSocket 端口和密码，再向 OBS 查询录像文件夹。
Seraphine 不会把密码写入自己的设置。
在 OBS 中改了录像目录后，点「保存并连接」即可重新获取。

一键配置支持 Windows 和 macOS 上标准安装的 OBS WebSocket v5 JSON 配置。
如果服务尚未开启，一键配置会先检查密码验证是否开启，再将原始 `config.json` 备份为同目录下的 `config.seraphine-*.bak`，只修改 `server_enabled`。
备份含有密码，请妥善保管。
同一网络的其他设备也可能连接到这项服务。
在 Seraphine 中停用录像关联只会断开连接，WebSocket 服务会保持开启。
如需关闭服务，请在 OBS 的「工具 → WebSocket 服务器设置」中操作。

如需手动配置，请先在 OBS 中启用 WebSocket，再在 Seraphine 中填写端口（默认 `4455`）和密码。
已使用一键配置时，先点「手动配置」。
选择 OBS 直接保存录像的本地文件夹，点「保存并连接」。
手动输入的密码只在本次运行期间有效。

自动录制默认关闭，需要先运行 OBS。
开启后，Seraphine 会在加载或游戏过程中确认你是本局玩家，随后开始录制。
训练模式、选英雄、观战和观看回放时不会自动录制。
如果客户端尚未提供对局模式，Seraphine 会在开局后补查一次。仍无法确认时会提示你，暂不自动开录。
游戏掉线重连时保持录制，对局结束 5 秒后请求 OBS 停录。
如果 OBS 已接受请求并报告正在启动，但 5 秒后仍未确认开录，Seraphine 会显示等待提示。
只要连接和对局仍能对应上，从 OBS 接受请求起最多等待 30 秒。
如果确认超时或无法判断录制归属，请到 OBS 检查，必要时手动停止。

手动热键始终可用。
需要录制训练模式时，仍可在 OBS 中手动开录。
已在录制的视频仍由你控制，手动停止后本局不会再次自动开录。
如果要在局末另录一段，请等 OBS 确认上一段已停止后再开录。
OBS 收到停止指令时无法指定具体哪段录像。
录制期间如果 OBS 连接中断、重新配置连接或退出 Seraphine，请到 OBS 检查，必要时手动停止。

启用自动改名后，确认战绩的录像会获得类似 `2026-12-16 13-58-35 [单双排] [胜利] 亚索 12-3-8 32m05s.mkv` 的文件名。
想保留原名，可以在录制前取消勾选「自动用英雄、胜负和 KDA 重命名录像」。
无法确认单局、连接中断、OBS 自动分段或无法排除自动转封装时，也会保留原名。

此功能默认关闭，仅连接本机 OBS。
自动关联只处理 OBS 报告且直接保存在所选目录中的录像。
Seraphine 不扫描录像目录，不覆盖已有视频，也不改写视频内容。
本地索引位于 Seraphine 配置目录下的 `recordings/library.sqlite3`，记录文件信息、对局 ID、账号标识的哈希值及用于命名的已核实战绩。
播放前，Seraphine 会核对录像所在目录、文件标识、大小和修改时间。

## 复盘录像

从侧边栏打开「媒体库」，选择一段录像，或点击「添加录像」收录已有的本地视频并保留原文件名。
排队时在「媒体库」看录像，进入英雄选择后可以继续看。
队友和对手的战绩会在后台加载，需要时可手动打开「对局信息」查看。
「选择媒体库目录」只切换当前查看的文件夹，OBS 的录制目录保持不变。
本地档案保存在当前系统用户的配置目录中。

如需离线复盘，在 Windows 安装目录下运行 `.\Seraphine.exe --review`，在 macOS 上运行 `/Applications/Seraphine.app/Contents/MacOS/Seraphine --review`，从源码运行时使用 `python main.py --review`。
此模式直接打开媒体库，无需启动游戏客户端、连接 OBS 或检查更新。
请先退出 Seraphine（如果关闭按钮只是把窗口收到托盘，请在托盘图标的菜单中选择**退出**）；它在运行时，这个命令只会显示它的窗口。

### 查找录像

使用录像上方的三个列表，可以只看某个英雄、只看胜利或失败，或只看某个游戏模式。
三个列表可以同时使用，也可以和搜索框一起用；名称后面的数字是在另外两个列表的当前选择下它有多少条，不计入搜索框的内容。
「片段」和「收藏」页同样支持；点击「清除筛选」会重置这三个列表。

Seraphine 在对局结束后改过名的录像，已经带有英雄和胜负。
保留原文件名的录像，会在英雄联盟客户端已打开、登录的是同一账号并且正停留在「媒体库」页面时自动查询。
客户端已经查不到的对局，以及你自己添加的其他视频，筛选时不会列出。

### 播放控制

从「录像」列表打开视频后，播放器默认暂停。
点击视频下方的进度条可以跳到对应位置，按住拖动可以快速浏览录像。
进度条上方的标记是对局事件，下方的标记是你的笔记和片段。

| 操作 | 方法 |
| --- | --- |
| 播放或暂停 | 按**空格键**，或单击视频画面。 |
| 后退或前进 | **←** / **→** 每次跳转 1 秒。播放键旁的按钮可跳转 1 秒或 5 秒，全屏时也可用。按住 **Ctrl** 跳转 30 秒，按住 **Shift** 跳转 1 分钟，按住 **Ctrl+Alt** 跳转 5 分钟。**Backspace** 回到开头。 |
| 后退或前进一帧 | **D** / **F**。 |
| 调整音量 | **↑** / **↓**、在视频画面上滚动鼠标滚轮，或拖动音量滑块。**M** 静音。Seraphine 会记住音量。 |
| 调整播放速度 | **X** 减速，**C** 加速，**Z** 回到 1×，再按一次恢复上次的速度。列表中可选 **0.25×**、**0.5×**、**0.75×**、**1×**、**1.5×** 和 **2×**。 |
| 全屏 | **Enter**，或双击视频画面；**Esc** 也可以退出。控制条在 2.5 秒后隐藏，移动鼠标时重新出现。 |
| 重复播放一段 | **[** 设置起点，**]** 设置终点，**\\** 关闭或重新打开重复播放。 |
| 上一个或下一个事件、笔记、片段 | **Shift+Page Up** / **Shift+Page Down**。 |
| 收藏当前画面 | **P**。 |
| 校准自动事件标记 | 「自动事件时间校准」这一行的 **−1 s** 和 **+1 s** 只移动当前录像中本局的事件标记，播放位置保持不变。 |

在 macOS 上，用 **Command** 代替 **Ctrl**，用 **Option** 代替 **Alt**。
Mac 键盘上，Backspace 是 **Delete** 键，**Fn+↑** / **Fn+↓** 相当于 Page Up / Page Down。
编辑笔记时，这些按键用于输入文字。
对局开始加载时，录像会暂停并退出全屏。「媒体库」仍停留在这段录像的原播放位置。
如果内置播放器无法播放录像或跳转到指定时间，可以选择「系统播放器」。

### 事件、笔记和片段

录制时，Seraphine 复用已有的 [Live Client 数据](https://developer.riotgames.com/docs/lol#live-client-data-api) 估算事件时间。
确认本人身份后才会标记个人击杀、死亡和助攻，小龙、大龙等事件则按全局记录。
录制暂停期间不计入录像时间，数据中断或停止录像前的最后几秒可能漏记事件。
如果一段连续录像包含同一账号、同一服务器的多场对局，且每局都采集到了独立的时间范围，就可以从各局分别打开。
手动添加的旧录像也可以写笔记和保存片段。

- 点击自动事件，可从事发前最多 4 秒开始回放。
  点击「重置事件时间」可撤销对自动标记的时间校准。
- 使用「添加笔记」记录判断，或用「保存片段」指定起止时间。
  在时间轴中选择笔记，可直接在列表下方修改正文，点击「保存」才会写入。
  要修改标签、时间、「失误」、「收藏」或片段范围，请点击「编辑」。
  点击「编辑」旁的垃圾桶并确认，可以删除所选笔记及其关联片段，原录像会保留。
  「连播片段」播放当前录像中的片段。
  「连播本页片段」会按顺序播放原录像中的对应区间。
  片段只保存起止时间，不生成新视频。
- 勾选「失误」并复用同一标签，就能对比最近 10 场已复盘对局和此前 10 场的情况。
  同一局的同类失误只计一场，手动添加的录像则按文件计数。
- 「导出时间轴字幕」将事件名称和标签写入 SRT 文件，笔记正文保持私密。

### 分享录像或片段

在播放器中打开「分享视频」，先核对范围。
仅在确实要分享完整文件、原声和原始元数据时选择整段录像。
对已保存的片段，可以先勾选静音，再点击「将片段另存为 MP4」。
导出片段需要本机安装支持 fd 输入协议及 libx264 的 FFmpeg。
导出会新建文件，失败时不会改为分享整段录像。

预览后再复制视频文件或创建链接。
「同一 Wi-Fi」仅在选定的局域网内以未加密的 HTTP 提供所选视频，有效期最长 10 分钟。
同一子网内拿到链接的人均可下载，请仅在可信网络使用，传完后停止分享或关闭窗口。
「Nextcloud 链接」需要自己的 HTTPS 服务器、用户 ID 和应用密码。
确认上传后，服务器会收到文件副本，程序将申请有效期为 7 天的只读链接，可选设访问密码，实际以服务器策略为准。
撤销链接后，远端文件仍保存在自己的账号内。
如上传中断或已关闭窗口，请在服务端核实是否留下文件或链接。
创建或撤销链接时，请等待 Nextcloud 确认后再关闭窗口。
如果切换账号或退出程序导致确认中断，可在本地日志中查找随机生成的文件名，再去 Nextcloud 核对。
二维码在本机生成。

### 按容量清理 OBS 录像

在正常连接模式下，打开「媒体库 → 清理录像」，设置上限并预览文件列表后再启用。
此功能默认关闭，按当前档案和文件夹保存设置，容量统计包括已建立索引的受保护录像。
保存设置时不会立即移走文件。
确认一次自动录制结束后，程序才会从最旧的合格自动录像开始移至系统回收站或废纸篓。
最新的自动录像、导入或手动录制的文件、无法核实来源的录像、跨对局或档案共用的录像，以及有笔记、收藏、片段或时间校准的录像均受保护。
受保护的文件可能使占用量仍超出上限。
移入回收站或废纸篓会移除媒体库记录，实际磁盘空间可能要等到清空后才释放。
如果提示移动中断，请先检查录像目录中以 `Seraphine-Recovery-` 开头的文件夹。

### 删除录像

在「媒体库 → 录像」中，点击目标录像右侧的「删除」，核对完整文件路径。
如需保留笔记，请先点击「取消」，再使用「备份当前档案」。

- 默认保留原视频。
- 如需同时移除原视频，请在 Windows 上勾选「同时将原视频移至回收站」，在 macOS 上勾选「同时将原视频移至废纸篓」。
  如果 Seraphine 无法核实文件，仍可单独删除媒体库记录。

点击「删除」确认后，这段录像的笔记、片段起止时间、收藏、事件标记、时间校准和**所有关联对局的链接**都会从媒体库中永久删除。
其他录像和已导出的备份会保留。
仅从回收站或废纸篓还原原视频，无法恢复媒体库中的数据。

### 迁移媒体库

「备份当前档案」会将所选目录中已完成关联的录像信息、笔记、标签、时间范围和账号哈希导出为 JSON 文件。
请妥善保存该文件，另行复制原视频并保留文件名。
在新设备上选择目标目录，点击「将备份恢复到当前目录」。
恢复时核对文件名、大小和每个文件最多 192 KiB 的内容抽样，此检查无法证明整个视频逐字节一致。
缺失或不匹配的文件会跳过，已有的本地编辑优先保留。
即使原视频不可用，也能将笔记保存在 JSON 中，但导出时无法抽样的录像不能自动重新关联。
如需完整保留待处理的改名任务，请退出 Seraphine 后备份配置目录中的整个 `recordings` 文件夹。

## 这个分支做了哪些改动 🔧
> 给关心实现、或来自上游的读者。
- **原生 macOS 支持**通过[平台适配模块](app/common/platform.py)定位应用包并连接客户端。
  部分窗口控制功能仅适用于 Windows。
- **PySide6 迁移**：界面框架由 PyQt5 切换为 PySide6 + [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)。
- **平台感知的自更新**：内置更新器读取本仓库的 [Releases](https://github.com/Ezeki3lRchy/Seraphine/releases)，并只下载与当前系统匹配的安装包（macOS 取 `.dmg`，Windows 取 `.7z`），不会把另一个平台的包推给你。启动时会自动检查更新，之后 Seraphine 一直开着时每小时再检查一次（打包版且开启 **自动下载更新** 时；对局中不检查），也可以在设置页手动检查。打包版会在 **后台下载、校验（SHA-256）并准备好新版本**（选人和对局中不会下载），下载进度显示在设置页「立即检查更新」卡片上和一个可关闭的提示条中（关闭提示条不会中断下载）；进入选人或对局时，后台更新器会暂停下载、校验和 Windows 解压。对局结束后会尽量续传，重新校验完整文件，必要时从头解压。Windows 采用小块解压，降低内存峰值。准备好后卡片上的按钮会变成 **重启以更新**。之后只提示你重启（「立即重启」/「稍后」）；准备好的更新在重启应用后依然保留，会直接再次提示而不重新下载。在 Windows 上，如果你正好落后一个版本，Seraphine 只下载有变化的文件，并先确认它们与你的安装相符；不相符或这个较小的下载出现任何问题时，会改为下载完整安装包。Windows 上安装更新时只备份和复制真正有变化的文件，因此更快。如果应用更新失败（例如有文件被占用），会还原并重新启动旧版本，并提示你用已下载好的安装包重试。不比当前版本新、或没有 SHA-256 摘要的发布，以及安装在 Seraphine 无法写入的文件夹时，仍走更新对话框。在设置中关闭 **自动下载更新** 即始终使用原来的更新对话框。Windows 上 1.4.5 及更早版本无法自行更新（「更新并重启」按钮是灰的），需要手动下载一次更新的版本。
- **自动发版**：把升 `VERSION` 的提交推到 `main`，[GitHub Actions](.github/workflows/release.yml) 就会自动打出 `Seraphine.7z`（Windows）和 `Seraphine.dmg`（macOS）并发布到同一个 Release，两个平台已安装的程序下次启动即提示更新。
- **一键发布脚本**：[`release_mac.sh`](release_mac.sh) 与 [`release_win.ps1`](release_win.ps1) 可手动完成「升版本 → 打 `.dmg` / `.7z` → 校验 → 发布到 GitHub Release」全流程。
- 在「对局信息」中，玩家的**账号等级**显示在名字下方，切换英雄时依然可见。
  有熟练度数据时，头像上的 **M** 标签显示所选英雄的熟练度等级。
  鼠标悬停在标签上可查看具体点数。
- **按模式过滤战绩**位于「设置 → 战绩」，开启后「对局信息」中的玩家卡片会按当前队列筛选战绩。
  在单双排和灵活排位中，如果已加载的战绩没有该队列的对局，近期战绩列表会留空。
  其他启用了筛选的队列遇到这种情况时，会显示该玩家最近的各模式对局。
- **评分**显示在「对局信息」的玩家卡和「生涯 → 概览」里，反映当前列表中近期 5v5 匹配对局的表现。
  鼠标悬停在分数上，可以看到有效局数以及 KDA、胜率、伤害、承伤、治疗、每分钟补刀、金币、参团率和视野各贡献了多少分。
  [评分规则](https://github.com/LeagueAkari/LeagueAkari/blob/4a4ff006869a9ca11f806ba7c48c515f6441fad8/src/shared/data-adapter/analysis/player/aggregate/akari.ts)来自 League Akari，按 [MIT 许可](app/resource/licenses/LeagueAkari.txt)引入。
  近期 KDA 和胜率根据有效对局合并计算，因此评分可能与各局分数的平均值不同。
  数据不足时只显示有依据的标签。
- **表现标签**包括每分钟补刀、全队伤害和承伤占比、场均问号次数、场均视野分等。
  鼠标悬停在标签或右侧的「+数字」上，可以查看依据。
  双方未筛选的最近一局相同且队伍明确时，才会显示「上局队友」或「上局对手」。
  只能确认曾在同一场比赛中出现时，显示「遇到过」。
  直播隐私模式会隐藏这些关系标签。
  在「生涯」中悬停在单局分数或旁边的省略号上，可以查看当局表现和标签。
  星号表示全场最高，悬停说明会区分全场最高和队内最高。
  完整 5v5 对局中，胜方单局排名最高的玩家获得 MVP，败方排名最高的玩家获得 SVP。
  重开或中止的比赛不发这两个标记。
- **对局评分**：战绩列表的每一行和对局详情页都会显示类似 OP.GG 的 0–10 评分，位于 MVP / SVP / 名次标记旁。排位局（单双、灵活）用一个拟合 OP.GG 真实评分的小模型打分（移植自 [lol-friends-ladder](https://github.com/ignaciomigliaro/lol-friends-ladder)，在其留出对局上平均误差约 0.3），需要从 Riot 对局服务器取每局结算数据，每局多一个请求。其他模式，以及取不到结算数据的排位局，用 Seraphine 自己的公式（参团率、伤害、KDA、承伤、金币、视野）。
- **玩家标签**：大厅 / 英雄选择 / 对局中的对局信息页，每名玩家的卡片上会显示小标签——所选英雄是其熟练度第一（10 万分以上）或占其近期对局至少 40%（至少 4 局）时显示 **绝活英雄**，连续 3 局起显示 **连胜 / 连败**。鼠标悬停在标签上可查看依据。
- **实时装备价值**按每位玩家当前所持装备的总价从高到低排列全场玩家，用「我」标出自己的英雄。
  对局信息页和可选的**装备价值悬浮窗**都会显示双方装备总价之差的走势。
  每根 K 线对应 30 秒内观测到的初始、最高、最低和最后一次差值。
  零线上方为我方领先，下方为敌方领先。
  观战时按蓝色方减红色方计算。
  走势从本局开始采集数据时记录，使用 Riot 官方 Live Client Data API（`127.0.0.1:2999`）。
  未花费的金币不计入装备价值，敌方装备以计分板最后显示的内容为准。
  斗魂竞技场和云顶之弈不显示该面板。
  在**悬浮窗 → 装备价值悬浮窗**中开启悬浮窗，可拖动、调节透明度或锁定以让鼠标穿透，仅适用于无边框和窗口模式。
- **冷却账本**（默认关闭，在 *悬浮窗 → 冷却账本* 中开启，面板大小在同一处的 *冷却账本大小* 中调整）：在召唤师峡谷中显示一个单独的小面板，每名敌人一行（上路、打野、中路、下路、辅助），每行有他的技能（Q W E R）、两个召唤师技能和最多三件带主动效果的装备（上路敌人没带传送时，第一行另有一个传送格）。看到敌人使用其中之一时，点击对应的格子，即按其常规冷却时间开始计时：Q W E R 显示剩余秒数，召唤师技能和装备显示它们恢复时的游戏时间；再点一次即取消。**每个计时都由你自己开始，不会自动检测。** 时间只是粗略值：使用的是游戏 Live Client Data API 中最后一次看到的敌人等级和装备，不计入符文、层数和冷却返还。技能、召唤师技能和装备的冷却时间来自 Riot 的 Data Dragon 和游戏客户端数据（经由 CommunityDragon），加点顺序来自 OP.GG，每个版本重建一次；应用会在后台从 OP.GG 更新本局敌人的加点顺序。带闪现且符文中有启迪系的敌人，在召唤师技能旁边还有一个**海克斯闪现**格（20 秒，显示剩余秒数，与闪现的计时互不影响）；游戏只提供符文系别而不提供具体符文，所以无论对方是否点了海克斯科技闪现罗网，这个格子都会出现。有充能的技能和召唤师技能（惩戒、维克兹 W、凯特琳 W）计时的是一层充能恢复的时间。没有固定冷却的技能（被动、开关类技能，以及冷却随层数缩短的维迦 W）没有计时。面板会响应点击，但从不抢走游戏的焦点；它角上的锁与装备价值悬浮窗共用同一个锁（解锁时可拖动）。其他模式下不显示。
- **玩法风格视图**：生涯页新增 **Overview / Play style（概览 / 玩法风格）** 切换。玩法风格基于本赛季样本（与 Performance 面板同一批，不额外请求：非国服最多 200 局，国服最多 150 局）统计：局数、胜率、KDA、游戏时长与英雄池；每分钟伤害 / 补刀 / 金币 / 视野与参团率；位置分布；本命英雄及前 3 / 前 5 英雄占比；蓝 / 红方胜率；英雄定位；按星期与时段的活跃度；以及近期对局的平均评分与 MVP / SVP 次数。可按 全部 / 单双排 / 灵活排位 筛选，鼠标悬停在数字上可查看计算方式。
- **英雄视图**：生涯页切换新增第三项 **Champions（英雄）**，按英雄列出本赛季对局：局数与胜负条、胜率、KDA 与场均击杀 / 死亡 / 助攻、参团率、平均评分（排位局）、对线领先率（对线期结束时金币和经验都领先对位的局数占比）、每分钟伤害与团队伤害占比、视野与插眼 / 排眼 / 控制守卫、场均与每分钟补刀和金币、多杀次数，顶部为“全部英雄”汇总行。点击列标题排序，点击英雄展开它对每个对位英雄的同样数据。与玩法风格使用同一样本和队列筛选，不含斗魂竞技场；只能使用客户端本地战绩列表时（没有完整对局数据）不提供对位、评分、对线领先率和参团率。
- **赛季统计**在非国服通过 Riot 对局服务获取最多 200 场对局，在国服通过腾讯 SGP 获取最多 150 场。
  如果对应服务不可用，Seraphine 可以使用客户端提供的较短战绩列表。
- **自定义房间显示双方**：在自定义对局的房间里，对局信息页就会加载双方队伍——自己所在的队伍在 **友方**，另一队在 **敌方**（观战者看到的是队伍 1 / 队伍 2）。机器人和观战者不查询；有人加入或换队时页面随之更新，只查询新加入的玩家。
- **打野路线**。在 **对局信息 → 敌方** 或 **友方** 点击打野玩家的小地图卡片。玩家分路为打野或携带惩戒，且身份和战绩可用时显示。进入游戏后，带惩戒的玩家就是打野。卡片先显示该玩家本局所用英雄的路线。在国服以外，如果近期对局里没有这个英雄，Seraphine 会在该玩家最近 100 局里继续找。仍然没有时，卡片会写明，例如 **没有盲僧 · 其他：7 局**，并显示其他英雄的路线。排位选人时，Seraphine 会从客户端和选人聊天室读出每位队友的分路和英雄。无法确定时，它会根据近期对局、英雄成就、所选英雄和闪现键位推测谁是打野，卡片标题为 **很可能是打野** 或 **可能是打野**，有时会有两位队友同时显示。打野锁定英雄后卡片会更新，进入加载界面后再核对。排位中一般要等到游戏开始加载，才能看到敌方卡片。数据来自该玩家近期已结束的召唤师峡谷打野对局，每局后台读取一次时间线，三个视图共用。
  - **开野去向** 按红蓝方、英雄和估计的开局营地分组。可切换分钟、点击分区筛选，数字代表局号，× 表示该玩家在所示时段内在同一区域有击杀或助攻。
  - **逐局路线** 显示前 14 分钟的位置采样。点击地图标记或时间可查看对应记录。虚线仅表示采样顺序，遇到缺失记录或回到基地时断开。1:00 的位置只能用来估计开野营地，无法确认每组野怪的击杀顺序。
  - **资源节奏** 对比打野本人首次参杀，以及该队在前 30 分钟首次拿到小龙、巢虫、先锋和大龙的时间。选中一局后，点击前 14 分钟内的事件可跳回地图。无记录的对局不计入相应的中位时间。所有数据均为历史记录，不追踪本局实时位置。原有分析算法移植自 League Akari（MIT）。
- **开黑识别和玩家备注**：对局信息页上，最近已加载的对局里至少 5 局在同一队的玩家会被标成同一个开黑小队，客户端给出的组队信息总会显示；你给收藏玩家写的备注会显示在他的卡片上。移植自 League Akari（MIT）。
- **战绩筛选**：生涯页的战绩可以按胜负、时间、英雄、位置和一起玩过的玩家筛选；“纯净样本”只看 10 分钟以上的匹配对局，排除重开、中止和人机对局。移植自 League Akari（MIT）。
- **赛后和聊天自动化**位于「自动化」页面，各项默认关闭。
  可选自动点赞、自动再来一局、自动匹配、离开时自动回复，以及大乱斗开局时提示队伍所在的红蓝方。
  这些功能移植自 League Akari（MIT）。
- **收藏玩家**：在生涯或战绩查询页面点击玩家名字旁的星标即可收藏；侧边栏的 **收藏的玩家** 页面列出收藏的玩家（最多 100 名），显示最近一次看到的段位、LP 和你自己写的简短备注，点击一行即可打开该玩家的生涯，不用再输入 Riot ID。
  拖动行可调整顺序，可按名字或备注筛选。
  打开列表时，Seraphine 会向英雄联盟客户端询问当前大区收藏玩家的最新段位和 LP；10 分钟内再次打开时，直接显示已经取得的段位。
  客户端无法回答的收藏玩家（客户端已关闭，或玩家在其他服务器），如果大区已知而且还没有保存过 LP，Seraphine 会把 Riot ID 和大区发送给 OP.GG 查询。
  OP.GG 的数据可能较旧，所以只有它的段位与保存的段位相同时才采用它的 LP。
  列表只保存在本机（与 `config.json` 同目录的 `saved_players.json`），游戏客户端关闭时也能查看；此时已知大区的玩家会从 OP.GG 打开，其他玩家需要客户端，当前客户端加载不到的玩家（其他服务器，或已删除的账号）保留最后一次看到的名字。
- **收藏的玩家 → 关系图** 显示至少同队两局的账号，包括没有收藏的队友。
  连接英雄联盟客户端后打开关系图，会查看当前大区每位收藏玩家最近 20 局的战绩，跳过斗魂竞技场、人机、自定义和重开局。
  可按**同队局数**或**同队天数**（按本地日期）查看，点击玩家可看所有多次同队的队友，点击连线可看两人的同队记录和当时的其他队友。
  图上一次最多显示 12 个账号和 16 条连线，同队记录不能证明玩家事先组队。
  点**刷新**可重新查询，点**停止**或离开关系图会停止加载，排队、选人和游戏期间暂停刷新。
  每位收藏玩家最近的同队名单、名字、账号和对局 ID 以及日期只保存在本机列表旁的 `saved_players.teams` 目录，关闭客户端后仍可查看。
  取消收藏时会删除这位玩家自己的记录，但仍可能在其他收藏玩家的战绩里看到这个账号。
- **段位都带 LP**：生涯页的单双排和灵活排位段位卡在「赛季最高」和「上赛季」旁显示 LP，例如「宗师 812 LP」。
  点开一场对局，每名玩家名字下方显示当前段位和 LP，例如「钻石 II 80 LP」。
  「对局信息」页每名玩家的卡片也会在赛季最高和上赛季旁显示 LP。
  窗口较窄时只缩写段位名（「D2 80 LP」），LP 始终完整显示。
  赛季最高和上赛季的 LP 来自 OP.GG，因为英雄联盟客户端只提供这两个段位的名称。
  如果玩家现在就在最高段位，而且当前 LP 比 OP.GG 的数字高，则显示当前 LP。
  OP.GG 没有记录到最高段位本身时，显示有记录的最好成绩：「钻石 I 45+ LP」表示在这个段位至少有 45 LP，「钻石 I (D2 80 LP)」表示有记录的最高段位是钻石 II 80 LP。
  记录包括 OP.GG 的数据、玩家当前的段位，以及 OP.GG 给出本赛季记录的开始时间后，Seraphine 从那时起保存在本机的段位。
  鼠标停在「赛季最高」上可以看到属于哪种情况。
  没有这类记录时只显示段位名称。
  为了取得赛季最高和上赛季的 LP，Seraphine 会把你在生涯页打开的玩家，以及「对局信息」页上每名玩家的 Riot ID 和大区发送给 OP.GG。
  国服和五人排位没有 OP.GG 数据，只有玩家正处于最高段位时才显示最高 LP，也不显示上赛季的 LP。
- **对局平均段位**：生涯页战绩列表的每一行在数据下方显示该局的平均段位（徽章、段位和小段），与 OP.GG 相同。显示的是对局当时的段位，来自 OP.GG；OP.GG 没有数据时（例如国服），使用 Seraphine 在对局开始时记录的段位，否则按玩家当前段位估算并以“≈”标注。灵活排位对局按灵活排位段位计算，其余队列按单双排段位；未定级的玩家不计入。
- **对局时间线**：对局详情 *图表* 视图的折线图下方新增时间线卡片，按游戏时间列出本局的击杀和目标，横轴与上方的图对齐：一行是图表里最近选中的玩家（默认是你）的击杀、阵亡和助攻，画成对方英雄的头像；一行是全场每次击杀，蓝色方在中线上方、红色方在下方；一行是巨龙、男爵、先锋、虚空巢虫、阿塔坎、防御塔和召唤水晶。把鼠标停在标记上可看到时间、参与的玩家以及那一刻两队的经济差。数据来自图表已经加载的对局时间线，不会额外请求。
- **游戏设置页面**可以在开局前修改游戏内设置、锁定设置，并[保存、导出和导入多份设置](#修改游戏内设置)。
  登录时，英雄联盟客户端会用账号里的设置替换本机设置，锁定后就不会被替换。
  Seraphine 不认识的设置会原样保留在文件中。
- **只运行一个 Seraphine**：再次启动 Seraphine 时，会显示已经打开的窗口，最小化时也一样，在 Windows 上收到托盘时也一样。
  在 Mac 上，请从托盘图标的菜单打开收到托盘的窗口。
- **开机自动启动**：*设置 → 通用* 中的开关，默认关闭。打开后，登录电脑时 Seraphine 会自动启动（Windows：注册表 `Run` 键下的当前用户项，不需要管理员权限；macOS：当前用户的 LaunchAgent）。只在打包版中可用，从源码运行时开关显示“不可用”。想让它启动后只留在托盘，请同时打开 *静默启动*。
- **排到对局不抢前台**（Windows，默认关闭）：找到对局时，英雄联盟客户端会自己把窗口弹到前台，外部程序无法阻止。打开 *自动接受对局* 卡片（在 *自动化* 页面）上的开关后，Seraphine 会在它弹出后立刻把它最小化，焦点回到你原来使用的窗口；客户端仍会闪现一下。进入英雄选择时，或者自动接受失败时，客户端会重新显示；你本来就在看客户端时，不会被最小化。
- **重新设计的悬浮提示**：装备、符文、评分、图表等悬浮提示改用跟随浅色 / 深色主题的卡片样式，不再是系统原生提示框。
- **更快的启动与浏览**：已缓存的图标不再排队请求，连接器并行初始化，对局详情只获取一次并复用。
- **五种界面语言**覆盖设置、历史战绩、OP.GG 出装、悬浮窗和更新提示，段位名称与相对时间也会跟随界面语言。
- **出错后继续运行**：遇到意外错误时只弹出带“复制详情”的提示，不再直接退出；连接游戏客户端失败时回到等待界面并自动重试；英雄选择阶段始终以最新的事件为准。
- **客户端关闭时的玩家页面**：没有连接英雄联盟客户端时，「生涯」页可以显示非国服玩家，数据来自 OP.GG。
  在「生涯」页的搜索框中按 name#tag 的格式输入 Riot ID，在旁边的框中选择大区，然后按回车。
  页面显示段位卡、最近 20 场对局和 OP.GG 自己的评分，展开某一行可以看到该局的全部十名玩家。
  Seraphine 会记住你最近一次在非国服登录的账号：客户端关闭时第一次打开「生涯」页会显示它，点击「回到我」也会回到它。
  已知大区的收藏玩家会从 OP.GG 打开。
  在连接非国服客户端时收藏或打开玩家，Seraphine 会保存其大区；更早版本收藏的玩家使用你记住的账号的大区。
  在来自 OP.GG 的页面上收藏玩家时，Seraphine 会保存该页面的大区。
  查询玩家不会让 OP.GG 更新数据，页面顶部会显示 OP.GG 上次更新该玩家的时间。
  需要更新时，点击「在 OP.GG 打开」，在网页上点击更新，再回到 Seraphine 点击「刷新」。
  限制：不支持国服；最多 20 场对局，没有「加载更多」；没有「出装」和「图表」视图；斗魂竞技场对局没有详情；没有「最近队友」，也不能按「一起玩过的玩家」筛选；分路任务（role quest）栏位里的鞋子不显示；对局的 MVP / SVP 标记只有在该玩家评分为全场最高时，或在展开该行之后才显示；除你记住的账号和从「收藏的玩家」页面打开的玩家外，没有「段位走势」；除你记住的账号外，收藏新玩家需要客户端。
  玩法风格视图和英雄视图只统计列表中本赛季的对局。
  Performance 面板把列表中的对局与来自段位的本赛季排位胜率作比较。
  Seraphine 会把你打开的每位玩家的 Riot ID 和大区发送给 OP.GG，展开某一行时还会发送该局在 OP.GG 的 ID。
  装备、符文、召唤师技能和英雄的数据及图标从 CommunityDragon 下载。
  记住的账号（名字、编号、大区和玩家 ID）和上次查询的大区保存在 `config.json` 中，游戏数据的副本保存在同目录的 `static` 文件夹中。
  「设置 → 通用 → 清除缓存」会删除这些副本。

## 上次未正常退出

上次运行未正常结束时，下次正常启动同一版本的 Seraphine 会提示一次。
提示中列出版本、平台和 **上次启动时间**（UTC）。
强制退出或断电也可能留下同样的记录，因此提示不会推断退出原因。
点击「打开日志文件夹」可以自行检查本机日志，点击「×」关闭提示。
配置目录中的运行记录只包含这三项信息，正常退出时会删除。
这项检查不会读取或上传日志，也不会采集进程内存。
离线回看、查询版本号和运行自检都不会改动这份记录。

## 常见问题 FAQ 🧐

### Q：我会因为使用 Seraphine 而被封号吗 😨？
Seraphine 的不同功能会使用英雄联盟客户端 API、Live Client 数据和外部服务。
使用本程序无法保证账号不受处罚。
详见下方的[免责声明](#免责声明)。

### Q：真的被封号了怎么办？
申诉或等待解封吧 😭

### Q：macOS 上提示「无法打开，因为无法验证开发者」/「已损坏」怎么办？
这是 Gatekeeper 对未签名应用的隔离。执行 `xattr -cr /Applications/Seraphine.app` 解除隔离即可（见[快速上手](#快速上手-)）。

### Q：macOS 上找不到英雄联盟客户端？
程序会自动扫描 `/Applications/League of Legends.app` 与 `~/Applications/League of Legends.app`。若装在别处，请在设置中手动指定客户端路径（指向 `.app` 包即可）。

### 为什么有些玩家有段位，却没有近期战绩？

Seraphine 会分别加载段位和战绩。
请检查「设置 → 战绩 → 按模式过滤战绩」，再对照该玩家「生涯」中的近期对局。
排位筛选没有匹配的对局，或战绩请求失败，都可能导致列表留空。
此时卡片可能显示「近期 0.00 KDA」，仅凭这个数字无法判断玩家实际表现。

客户端关闭时，「生涯」页的段位和对局都来自 OP.GG。
此时如果 OP.GG 没有该玩家的近期对局，或对局请求失败，列表也会留空，页面上会说明是哪一种情况。
如果 OP.GG 的数据比较旧，点击「在 OP.GG 打开」，在网页上点击更新，再回到 Seraphine 点击「刷新」。

### 在哪里查看某个英雄的胜率？

打开「生涯 → 英雄」，选择想查看的队列。
统计范围取决于已获取的赛季样本，可能只涵盖部分对局。

### 客户端断开连接或闪退时，应该反馈哪些信息？

请提供 Seraphine 版本、操作系统以及出现问题前的操作。
分享截图或日志前，请移除客户端令牌、密码和玩家标识。
macOS 打包版将日志保存在签名应用包外，默认目录为 `~/Library/Application Support/Seraphine/log/`。

## 自己打包可执行文件 📂

### Windows（`.7z`）
请用 Python 3.12 创建打包用的虚拟环境。
构建时使用 [requirements-build.txt](requirements-build.txt) 和 [requirements.txt](requirements.txt) 中指定的依赖版本。

```powershell
python -m venv .build-venv-win
.\.build-venv-win\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
```
[`requirements-build.txt`](requirements-build.txt) 就是 [`requirements.txt`](requirements.txt) 加上固定版本的 PyInstaller，CI 构建也使用它。
用 [`Seraphine.win.spec`](Seraphine.win.spec) 打包（它对应 macOS 的 [`Seraphine.spec`](Seraphine.spec)：带 `logo.ico` 的 EXE、保留 Windows 专用的 `fix_lcu_window.exe`、把 `app/resource` 作为 datas 打入）：
```powershell
pyinstaller --noconfirm Seraphine.win.spec
```
产物在 `dist\Seraphine\`。PyInstaller 6.x 会生成 `_internal\` 布局（`Seraphine.exe` 在根，其余依赖在 `_internal\` 下）——这没问题：`main.py` 启动时 `os.chdir` 到 `_MEIPASS`（即 `_internal`），资源也打在那里，相对路径正常解析。

最后生成根级 `filelist.txt`（以及 `filemanifest.txt`，记录每个列出文件的 sha256 与大小），把 `dist\Seraphine\*` 以 **文件位于压缩包根目录**（不嵌套顶层文件夹）的方式打成 `Seraphine.7z`，以满足 **在装更新器** 的契约（若安装包带有 `filemanifest.txt`，它先逐个文件与安装目录比对，跳过内容已相同的文件；然后备份将被替换的文件，把新文件合并覆盖到安装目录并校验其哈希——任一步失败则还原备份——最后删除旧 `filelist.txt` 中列出、而新安装包已不再包含的文件；没有 `filelist.txt` 的安装包会被拒绝，没有 `filemanifest.txt` 的安装包按原方式安装）。这一步由 [`tools/pack_win.ps1`](tools/pack_win.ps1) 完成（下方的 [`release_win.ps1`](release_win.ps1) 和 `build_windows` 工作流共用它）：装有原生 7-Zip 时用 7-Zip 打包（`-Packer auto`；CI 用 `-Packer 7z`），否则用 `py7zr`。然后检查压缩包能被 `py7zr`（已安装的应用用它解压）完整还原为构建目录：
```powershell
.\tools\pack_win.ps1 -DistDir dist\Seraphine -Out dist\Seraphine.7z -Python python -Packer auto
python tools\check_archive.py dist\Seraphine.7z dist\Seraphine
```

### macOS（`.dmg`）
[make_mac.sh](make_mac.sh) 使用仓库根目录下的 `venv`，在生成磁盘映像前检查应用包中的两个版本字段是否与 `VERSION` 一致。

```shell
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements-build.txt
./make_mac.sh
```
脚本使用 [`Seraphine.spec`](Seraphine.spec) 打出 `Seraphine.app`，并制作带 `/Applications` 拖拽目标的 `dist/Seraphine.dmg`（未签名）。

### 更新界面翻译

运行 `python tools/update_translations.py` 更新 Qt 翻译文件，包括游戏模式和通用控件的文字。
用 Qt Linguist（`pyside6-linguist`）编辑 `app/resource/i18n` 下的 `.ts` 文件，保留 `%1` 和 `{version}` 等占位符。
运行 `python tools/update_translations.py --compile` 编译翻译，并同时提交修改过的 `.ts` 源文件和生成的 `.qm` 文件。

### 一键发布 macOS 版本（维护者）
[release_mac.sh](release_mac.sh) 会更新版本、构建并校验应用，再推送提交并通过已登录的 GitHub CLI 发布磁盘映像。
请将发布示例中的 `X.Y.Z` 替换为目标版本号，并准备好发布说明。

```shell
./release_mac.sh X.Y.Z --notes-file NOTES.md --push
```
`--dry-run` 可在不实际改动的情况下预览每一步。

### 一键发布 Windows 版本（维护者）
[release_win.ps1](release_win.ps1) 会构建并检查压缩包，用各个受支持的更新器测试从上一版 Windows 安装包升级，并对打包后的程序运行 `--version` 和 `--selftest`。
脚本先上传安装包，再上传清单，替换已有安装包时会先移除旧的增量包。
只有自动发布工作流会生成新的增量包。
用 `-Venv` 指定上面创建的虚拟环境，从新的版本提交创建发布时需要加上 `-Push`。

```powershell
.\release_win.ps1 X.Y.Z -NotesFile NOTES.md -Venv .\.build-venv-win -Push
```
两个平台共用同一版本的 Release。
如果 `app/common/config.py` 中已是目标版本，脚本会跳过版本修改。
脚本会将文件上传到已有的 Release，必要时创建新的 Release。

两个平台共用一个版本标签，让各自的更新器都能找到最新发布。
本地演练时，直接从仓库读取当前版本号。

```powershell
$version = python tools/read_version.py
.\release_win.ps1 $version -DryRun -Venv .\.build-venv-win
```

演练会实际构建、打包并测试当前版本，跳过版本修改、推送和发布。
更新测试需要读取发布信息并下载上一版 Windows 安装包。
如果 `gh` 已登录，脚本会通过 `gh api --paginate --slurp` 只读查询发布记录。请使用支持这两个选项的 GitHub CLI 版本。
否则，脚本会从本地标签读取依赖版本，通过 GitHub 公开 API 查找上一版安装包。
只有明确需要省略清单时才使用 `-NoManifest`。

**自动发版：** 也可以完全不跑脚本。修改 `app/common/config.py` 里的 `VERSION`，提交并推送到 `main`，工作流 `release`（[`.github/workflows/release.yml`](.github/workflows/release.yml)）会自动打出 `Seraphine.7z` 和 `Seraphine.dmg` 并发布为该版本的 Release（若 Release 已存在则上传到其上）。Release 已有的文件不会重新打包，两个都在时不做任何事。手动运行（`gh workflow run release.yml`）会补上当前版本 Release 缺少的文件。

自动发布（`release.yml`）与测试并行构建，每一部分只在自己的检查通过后发布：Windows 安装包需要它的测试、构建以及在上一版本之上的更新测试；macOS 安装包需要它的测试与构建；Windows 增量包（只含变化的文件，供正好落后一个版本的用户使用）只随 Windows 安装包发布，并且要通过自己的等价性检查与更新测试——增量包失败绝不会拦住完整安装包。若某个版本的更新代码在用户处出问题：删除 Release 上的 `.delta` 资源（所有客户端改用完整安装包）、在 `document/ver.json` 中设置 `noDelta` / `noResume`，或在下一个版本的升版本提交里把 `tools/release_flags.json` 设为 `"noManifest": true`。

Windows 完整包升级会并行验证三种旧安装，分别保留原清单、移除清单和使用不匹配的清单。若上一版未附带清单，只需验证原安装。增量包在安装前还要通过逐文件比对，确认旧版加上增量包可以还原完整新版。两种升级验证都会实际使用新版应用的解压器。

### 仅构建，不发布

在 GitHub Actions 中手动运行 [build_windows.yml](.github/workflows/build_windows.yml) 或 [build_macos.yml](.github/workflows/build_macos.yml)。
选择已包含目标 `VERSION` 的分支或标签。
向 `main` 推送版本变更会触发独立的自动发布工作流。
构建完成后，下载 `Seraphine-win-X.Y.Z` 或 `Seraphine-mac-X.Y.Z` 产物。

## Riot 声明 📢
Seraphine is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

**参考译文**：Seraphine 未经 Riot Games 认可，也不代表 Riot Games 或任何官方参与制作或管理 Riot Games 产品的人的观点或意见。Riot Games 及其所有相关产物均为 Riot Games, Inc 的商标或注册商标。

## 免责声明
本程序为在 GitHub 仓库开源的代码，以及在 Release 或官方群组中上传的二进制文件。本环节旨在让用户更全面详尽地了解本程序及可能风险，以便在使用前及过程中做出充分的风险评估和明智决策。

1. 本程序的目的是通过为玩家提供**游戏外**辅助功能，从而提供更好的游戏体验。我们不鼓励、不支持任何违反 Riot 及腾讯规定、或可能导致游戏环境不公平的行为。
2. 本程序的代码实现遵守 [Riot Policies](https://developer.riotgames.com/policies/general)，提供的功能符合 [《英雄联盟》游戏插件公约](https://lol.qq.com/webplat/info/news_version3/152/4579/4581/m3106/201509/381618.shtml) 的要求。
3. Seraphine 通过英雄联盟客户端和相关服务读取游戏数据。
   在「游戏设置」页面保存、导入或还原时，会修改游戏的设置文件（`PersistedSettings.json`、`game.cfg` 和 `input.ini`），也可以将它们设为只读。
   客户端打开时，还会修改你账号里的设置。
   经你确认后，OBS 配置功能可以开启本机 WebSocket 服务。
4. 我们尽力保证程序本体及游戏客户端的稳定性，但在具体游戏环境以及 Riot / 腾讯服务更新（如反作弊系统等保护手段更新）的过程中，使用本程序可能对您的游戏体验产生负面影响，如客户端崩溃、账号封禁等。
5. 使用本程序所产生的一切后果由您自行承担，我们不对任何直接或间接损失负责。用户在决定使用本程序时，应充分考虑并自行承担由此产生的所有风险和后果。
6. 我们保留随时修改本免责声明的权利，请定期查阅以获取最新信息。

在使用本程序之前，请确保您已详细**阅读**、**理解**并**同意**上述条款；同时请遵守相关游戏规则，共同维护健康公平的游戏环境。

## 参考资料 👀

### 更新时看哪些项目

感谢下列项目的维护者分享代码、文档和产品经验。
复查新版本时，从右栏查看上次对照后有哪些变化，再对照中栏的 Seraphine 模块判断是否需要跟进。

<!-- reference-probe:start -->

| 项目 | 在 Seraphine 中参考什么 | 更新入口 |
| --- | --- | --- |
| [League Akari](https://github.com/LeagueAkari/LeagueAkari) | [战绩筛选](app/lol/history_filter.py)、[组队识别](app/lol/premade.py)和[自动化](app/lol/automation.py)已有 MIT 移植代码，也可对照选人、对局分析和客户端工具。 | [自 v1.5.1 以来的改动](https://github.com/LeagueAkari/LeagueAkari/compare/v1.5.1...dev) · [发行版](https://github.com/LeagueAkari/LeagueAkari/releases) · [许可](https://github.com/LeagueAkari/LeagueAkari/blob/v1.5.1/LICENSE) |
| [Outplayed](https://www.overwolf.com/app/overwolf-outplayed) | 对照 [OBS 录制](app/lol/recordings.py)、[录像库](app/view/media_interface.py)、片段分享和容量管理的使用体验，仅参考公开产品行为。 | [版本记录，从 v180 往后看](https://support.overwolf.com/support/solutions/articles/9000304979-outplayed-release-notes) · [分享规则](https://support.overwolf.com/support/solutions/articles/9000284628-outplayed-sharing-clips-faq) |
| [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) | 本分支的原项目，核对客户端连接、工具整合和旧版行为。 | [提交记录](https://github.com/Zzaphkiel/Seraphine/commits) |
| [LCU 与 Riot Client API 社区文档](https://github.com/KebsCS/lcu-and-riotclient-api) | 客户端更新后，核对[接口适配](app/lol/connector.py)中的路径、参数和响应字段。 | [文档改动](https://github.com/KebsCS/lcu-and-riotclient-api/commits) · [Riot 开发者文档](https://developer.riotgames.com/docs/lol) |
| [CommunityDragon](https://www.communitydragon.org/docs/assets) | 核对[英雄、物品和图标](app/lol/static_source.py)的资源路径及版本差异。 | [按补丁查资源](https://raw.communitydragon.org/) |
| [OBS WebSocket](https://github.com/obsproject/obs-websocket) | 核对自动录制的启动、停止、输出路径和断线处理。 | [协议](https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md) · [发行版](https://github.com/obsproject/obs-studio/releases) |
| [fix-lcu-window](https://github.com/LeagueTavern/fix-lcu-window) | 跟进 Windows 客户端窗口缩小和缩放异常的修复。 | [提交记录](https://github.com/LeagueTavern/fix-lcu-window/commits) |
| [OBS Studio](https://github.com/obsproject/obs-studio) | 跟进当前 OBS 内置的 WebSocket 服务、录像格式和编码器变动。 | [发行版](https://github.com/obsproject/obs-studio/releases) |

<details>
<summary>其他跟踪项目</summary>

以下项目来自 [League Akari 的参考列表](https://github.com/LeagueAkari/LeagueAkari/blob/v1.5.1/README.md#4-references)，仅作为调研线索，Seraphine 不依赖这些项目的代码。

| 项目 | 值得对照的内容 | 更新入口 |
| --- | --- | --- |
| [Pengu Loader](https://github.com/PenguLoader/PenguLoader) | 游戏客户端更新后的兼容性记录。 | [提交记录](https://github.com/PenguLoader/PenguLoader/commits) |
| [Joi](https://github.com/watchingfun/Joi) | 多种助手工具的组织方式。 | [提交记录](https://github.com/watchingfun/Joi/commits) |
| [vscode-league-respawn-timer](https://github.com/LeagueTavern/vscode-league-respawn-timer) | 简洁、可选的游戏状态展示。 | [提交记录](https://github.com/LeagueTavern/vscode-league-respawn-timer/commits) |
| [LeaguePrank](https://github.com/LeagueTavern/LeaguePrank) | 可选的界面个性化设计。 | [提交记录](https://github.com/LeagueTavern/LeaguePrank/commits) |

</details>

<!-- reference-probe:end -->

移植代码前，请先核对对应版本的许可和 [Riot 政策](https://developer.riotgames.com/policies/general)，保留必要的署名和许可文本，并在改动中记录来源提交和回归测试。
上表给出公开的对照起点。
探针将每次核对到的版本和提交保存在本地。

#### 检查参考项目更新

规划新版本前，在项目根目录运行 `python3 tools/reference_probe.py check`。
[探针](tools/reference_probe.py)从上面两个表格的第一列读取项目，检查 GitHub 正式版与默认分支、Outplayed 版本记录和 CommunityDragon 资源版本。
打开 `docs/ideas/reference-updates/` 下的 `latest.md` 查看差异，`roadmap.md` 查看候选功能，`technical-review.md` 查看本地模块与验收方法。
[匹配规则](tools/reference_ideas.py)会把更新线索与本地代码及已有取舍对照，是否采纳由维护者决定。
核对后运行 `python3 tools/reference_probe.py accept <检查编号>` 推进成功来源的基线，失败的来源保留原记录。
如已有被 Git 忽略的本地规划文档，可运行一次 `python3 tools/reference_probe.py link-docs` 添加报告入口。
想从已有版本中寻找改进机会，可用 `check --review-current outplayed` 或 `check --review-current LeagueAkari/LeagueAkari` 重新审阅当前正式版。
首次常规检查只记录所见版本，不把已有功能计为新增。
报告会标明不完整的检查，并保留往期证据。
选定值得讨论的条目后，运行 `python3 tools/reference_probe.py add-to-backlog REF-diagnostics`，将编号替换为 `roadmap.md` 中的候选编号。
这会在已有且被 Git 忽略的七列表格 `docs/ideas/feature-backlog.md` 中追加一行，并保留对应的证据和验收条件。
在原表中将状态改为 `paused`、`declined` 或 `released`，以后便不再推荐该项。
报告只保存在本地，探针不会安装更新、上传笔记或随游戏运行。

### 开发资料

- GUI 基于 [PySide6](https://doc.qt.io/qtforpython/) 以及 [zhiyiYo/PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) 实现，异步通过 [qasync](https://github.com/CabbageDevelopment/qasync) 桥接到 Qt 事件循环。

- LCU API 使用方法及汇总详见
  - https://riot-api-libraries.readthedocs.io/en/latest/lcu.html#lcu-explorer
  - https://hextechdocs.dev/tag/lcu/
  - https://developer.riotgames.com/docs/lol
  - https://www.mingweisamuel.com/lcu-schema/tool/#/

  以及其他使用 LCU API 的优秀项目
  - https://github.com/KebsCS/KBotExt
  - https://github.com/XHXIAIEIN/LeagueCustomLobby
  - https://github.com/7rebux/league-tools

- 锁定游戏设置相关请见
  - https://www.bilibili.com/video/BV1s84y1x7ub

- 修复客户端无限转圈 / 缩成一块 BUG 请见
  - https://www.bilibili.com/video/BV1Cw41147iS
  - https://github.com/LeagueTavern/fix-lcu-window

- 排位评分模型（特征与权重，MIT）
  - https://github.com/ignaciomigliaro/lol-friends-ladder

- 游戏资源获取请见
  - https://raw.communitydragon.org/latest/
  - https://github.com/CommunityDragon/Docs/blob/master/assets.md

- Fluent Icons 资源获取请见
  - https://fluenticons.co/outlined
  - https://github.com/microsoft/fluentui-system-icons/blob/main/icons_regular.md

## 帮助我们改进 Seraphine 😘

在「生涯」浏览战绩后，你可能会看到一次给 Seraphine 点 Star 的邀请。
选择「打开 GitHub」会进入项目主页，是否点 Star 由你决定。
选择「不用了，谢谢」或按 Esc 即可关闭邀请。
只要保留本机设置，更新后也不会再次提醒。

使用过程中遇到任何 BUG 或不符合预期的行为，欢迎提出 [issue](https://github.com/Ezeki3lRchy/Seraphine/issues)（请先善用搜索，看看是否已有相关讨论）。功能上的添加或修改建议同样欢迎，[PR](https://github.com/Ezeki3lRchy/Seraphine/pulls) 大欢迎！

## 致谢 🥳
- 感谢 [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) 原项目及其所有贡献者——本分支站在他们的肩膀上完成跨平台移植。
  <p align='center'>
    <a href="https://github.com/Zzaphkiel/Seraphine/graphs/contributors">
      <img src="https://contrib.rocks/image?repo=Zzaphkiel/Seraphine">
    </a>
  </p>
- 大乱斗英雄 Buff 数据来自 [League of Legends Wiki](https://wiki.leagueoflegends.com/en-us/Module:ChampionData/data)（[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)），其中的倍率已换算为百分比。数据文件 `app/resource/aram/aram_buffs.json` 仍按该许可证发布。

## 许可证 ⚖️
- 对于非商用行为，Seraphine 使用 [GPLv3](https://github.com/Ezeki3lRchy/Seraphine/blob/main/LICENSE) 许可证。
- 禁止一切针对代码以及二进制文件的商用行为。
