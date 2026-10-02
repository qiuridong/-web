# 大青虫(CyanBug)每日签到

> 站点:https://cyanbug.net/(NexusPHP 框架的 PT 私有种子站,Cloudflare 防护)
> 实现:用户提供登录 cookie(`c_secure_pass`),脚本走 NexusPHP 标准签到 endpoint。
> **不实现** 用户名/密码登录(避开 Cloudflare turnstile / captcha 挑战)。
> 与 `ptfans` 脚本同源同流程,按大青虫实抓 HAR 适配了解析正则。

## 字段

| key | type | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `cookie` | secret | 是 | — | 登录后的 cookie 字符串。**必须包含** `c_secure_pass=...` 项 |
| `random_delay_sec` | integer | 否 | 1800 | 启动后随机 sleep 0~N 秒,默认 30 分钟,均匀分布签到时刻 |
| `user_agent` | string | 否 | Edge 150 UA | 自定义 UA,建议保持与抓包浏览器一致 |
| `skip_if_signed` | boolean | 否 | true | 已签到时直接返回 success,不再请求 `/attendance.php` |

## Cookie 怎么拿

1. 浏览器(Edge / Chrome 都行)登录 https://cyanbug.net/(勾"记住我"延长有效期)
2. F12 打开开发者工具 → 顶部 **Application**(应用)标签 → 左侧 **Storage** → **Cookies** → 选中 `https://cyanbug.net`
3. 找到 **`c_secure_pass`** 这一行(必需,~150 字符的 base64),复制其 Value
4. 拼成 `c_secure_pass=eyJ1c2VyX...` 字符串粘贴到面板的 Cookie 字段(secret 类型,会被 Fernet 加密落库)
5. 若顺手把其它 cookie 也带上也可,格式 `name1=val1; name2=val2`

### `c_secure_pass` 有效期

大青虫的 `c_secure_pass` 是 NexusPHP 签发的长期 cookie:

- HAR 实抓样本的 `expires` 字段约为签发后 **1 年**
- 远长于普通 PHP session,通常不需要频繁更新
- 改密 / 主动退出 / 站点 reset cookie 会失效

## 签到奖励规则(站点公示,2026-07 实抓)

- 首次签到获得 **100** 魔力值
- 每次连续签到额外 +100,直到 **10000 封顶**
- 连续签到第 **10** 天额外 +2000;第 **20** 天额外 +5000;第 **30** 天额外 +10000
- 断签可用**补签卡**补(本脚本不实现补签,只在 data 里报告补签卡张数)

## 签到时刻策略

- `default_cron: "30 9 * * *"` — 调度器每天北京时间 9:30 触发(与 ptfans 的 9:00 错开)
- `random_delay_sec: 1800` — 脚本进程启动后随机 sleep 0–1800 秒
- 综合效果:实际签到时刻均匀分布在 9:30–10:00 之间,避开整点峰值
- 调试时把 `random_delay_sec` 设 0 即可立即签到

## 本地测试

脚本可独立运行,不依赖主程序的 sandbox runner。

```powershell
# 1. 装依赖
pip install httpx

# 2. 进入目录(注意中文路径需引号)
cd "E:\签到脚本多合一\scripts\cyanbug"

# 3. 设置 cookie 与 delay,跑一次
$env:CYANBUG_COOKIE = "c_secure_pass=eyJ1c2VyX2lkIjoxMjM0NSwiZXhwaXJlcyI..."
$env:CYANBUG_DELAY  = "0"      # 跳过随机延迟
$env:CYANBUG_DEBUG  = "1"      # 打开 DEBUG 日志,看 URL
python main.py
```

输出示例(签到成功):

```json
{
  "success": true,
  "message": "签到成功 / 获得 100.0 魔力值 / 连续 1 天 / 第 5 次 / 今日排名 3017",
  "data": {
    "already_signed": false,
    "user": "example",
    "user_id": 12345,
    "bonus": 3009.6,
    "bonus_per_hour": 36.744,
    "bonus_gained": 100.0,
    "total_times": 5,
    "continuous_days": 1,
    "today_rank": 3017,
    "retro_cards": 0
  }
}
```

输出示例(已签到跳过):

```json
{
  "success": true,
  "message": "今日已签到(首页确认,今日得 100.0 魔力值)",
  "data": {
    "already_signed": true,
    "user": "example",
    "user_id": 12345,
    "bonus": 3009.6,
    "today_gain": 100.0,
    "retro_cards": 0
  }
}
```

退出码:成功 = 0,失败 / 异常 = 1。

或者一次给完整 JSON config:

```powershell
$env:CYANBUG_CONFIG = '{"cookie":"c_secure_pass=eyJ1...","random_delay_sec":0,"skip_if_signed":true}'
python main.py
```

## 接口逆向(给后人看 / 检修参考)

来自 `D:\大青虫.har` 抓包(Edge 150 / 2026-07-16):

| 用途 | 方法 + 路径 | 关键参数 |
|---|---|---|
| 首页(读用户名 + 已签状态) | `GET /index.php` | cookie: `c_secure_pass=<base64>` |
| 签到(此请求即完成今日签到) | `GET /attendance.php` | cookie: `c_secure_pass=<base64>` |
| 登录(本脚本不实现) | `POST /takelogin.php` | NexusPHP 标准登录表单,极可能触发 Cloudflare challenge |

### NexusPHP 签到机制

NexusPHP 的签到是**纯粹幂等的 GET 请求** —— 一访问 `attendance.php` 就完成签到,不需要 POST,不需要 CSRF token:

- 首次访问当日 `attendance.php` → 触发签到 + 返回 `<h2>签到成功</h2>` + 详情段 + FullCalendar 日历
- 同日二次访问 → 不再加分
- 因此本脚本**先访问 `/index.php`** 读顶部用户区,通过 `[签到已得X]` vs `[签到得魔力]` 字样判断当日状态;只有未签时才请求 `/attendance.php`

### 顶部用户栏状态识别(大青虫实抓)

| HTML 模式 | 含义 |
|---|---|
| `<a class="nav-btn" href="attendance.php">[签到已得100, 补签卡: 0]</a>` | 今日已签,得 100 魔力,补签卡 0 张 |
| `<a href="attendance.php" class="nav-btn">[签到得魔力]</a>` | 今日未签,可签 |

⚠️ 与 ptfans 的差异:大青虫"已得"和数字之间**无空格**,且两种状态的属性顺序不同(正则已兼容)。

### 签到响应解析模式

`attendance.php` 首次访问的响应 HTML 中,关键段(实抓原文):

```html
<h2 align="left">签到成功</h2>
<table ...>
  <p>这是您的第 <b>5</b> 次签到，已连续签到 <b>1</b> 天，
     本次签到获得 <b>100</b> 个魔力值。点击白色背景的圆点进行补签。
     你目前拥有补签卡 <b>0</b> 张。
     <span style="float:right">今日签到排名：<b>3017</b> / <b>3017</b></span></p>
</table>
```

正则提取:`本次签到获得 <b>(N)</b>` / `这是您的第 <b>(N)</b>` / `已连续签到 <b>(N)</b>` / `今日签到排名：<b>(N)</b>` / `补签卡 <b>(N)</b> 张`。

### 大青虫特有解析点(与 ptfans 的差异)

| 解析项 | 大青虫 HTML | 差异 |
|---|---|---|
| 用户名 | `<a href="https://cyanbug.net/userdetails.php?id=..." class='User_Name'><b>名字</b></a>` | class 用**单引号**,href 是绝对 URL |
| 魔力值 | `<a class='nav-btn' href="mybonus.php">魔力值 使用:3,009.6</a>` | 在 mybonus 链接文本里,带千分位逗号 |
| 时魔 | `<font class='color_mybonus'>当前时魔:</font>36.744` | ptfans 无此项;解析进 `data.bonus_per_hour` |
| 补签卡 | 导航 `[签到已得100, 补签卡: 0]` + 正文 `补签卡 <b>0</b> 张` | 解析进 `data.retro_cards` |

### 最小 cookie 集

- 必需:`c_secure_pass` —— NexusPHP 唯一登录态 cookie(含 `user_id` + `expires` + 签名)

`c_secure_pass` 是 base64 编码的 JSON + 签名,典型形式:
`eyJ1c2VyX2lkIjoxMjM0NSwiZXhwaXJlcyI6MTgxNTIyMzcyM30.<64字符 hex 签名>`(URL-encoded)。

## 已知局限

1. **Cookie 会过期** —— `c_secure_pass` 有效期约 1 年,改密 / 主动 logout / 站点重置会失效。签到失败若 message 含"cookie 已过期"即提示用户重新提供。
2. **Cloudflare challenge 概率触发** —— 若你 IP 进 CF 黑名单或同 IP 大量访问 cyanbug.net,可能首次访问就收到 challenge HTML,脚本会返回 `Cloudflare 拦截` 错误。
3. **页面正则可能因主题升级失效** —— 若站点升级/换主题,顶部 HTML 结构可能变化,需重抓 HAR 并更新 `RE_SIGNED_TODAY` / `RE_NOT_SIGNED` / `RE_GAIN_BONUS` 等正则。
4. **没有自动登录 / 补签** —— cookie 过期由用户重新登录浏览器后粘贴解决;补签请人工操作。

## 故障排查

| RunResult.message 模式 | 原因 | 处理 |
|---|---|---|
| `Cookie 字段为空 ...` | 没填 cookie | 在面板 Cookie 字段填入 |
| `Cookie 字符串中未找到 c_secure_pass=...` | cookie 不全或复制错了站点 | 重新从 cyanbug.net Application 面板复制 `c_secure_pass` |
| `首页未识别到用户名 ... cookie 已过期` | cookie 失效 | 重新登录浏览器复制新 cookie |
| `Cloudflare 拦截(HTTP 403/503/429)...` | CF 风控 | 检查 IP / 换 UA / 短期降低频率 / 关 VPN |
| `首页 HTTP <非200> ...` | 网络异常 / DNS / 服务器宕 | 看 message 详细,稍后重试 |
| `签到接口响应未识别(无成功/失败 H2)...` | 页面改版 | 看 data.html_excerpt 字段,联系开发者更新正则 |

## 相关文件

- `manifest.yaml` — 字段定义、调度默认值、runtime 声明
- `main.py` — 唯一入口,暴露 `run(config, context) -> RunResult`
- `requirements.txt` — `httpx>=0.27`
- `icon.svg` — 32×32 单色 lucide 风格图标(毛毛虫)
