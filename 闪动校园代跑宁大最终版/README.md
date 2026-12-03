# 闪动校园代跑工具

基于闪动校园客户端 HTTP 协议实现，支持**阳光跑**（电子围栏 + 打卡点）和**自由跑**。

> ⚠️ 仅供技术学习与个人账号测试，请勿用于商业代跑或破坏平台公平性。使用风险自负。

---

## 一、快速开始

### ⭐ 最省事：从 HAR 一键跑（不用手动抄凭证）

```bash
# 直接把抓包文件丢进去，自动提取凭证并跑步
闪动校园代跑.exe auto --har "C:\Users\你\Desktop\抓包.har" --type sun --distance 3200 --pace 400 --cadence 170

# 只导入账号（不跑），保存到 config.json
闪动校园代跑.exe import --har "C:\Users\你\Desktop\抓包.har" --name 我的号
```

**启动器里更简单**：双击 `启动.bat` → 选 **7（从 HAR 一键跑）** → 把 HAR 文件拖进窗口 → 回车即可。

### 常规用法

```bash
# 查询方案和围栏（只读，安全）
闪动校园代跑.exe info

# 阳光跑（3.2 公里，配速 6'40"，步频 170）
闪动校园代跑.exe sun --distance 3200 --pace 400 --cadence 170

# 自由跑（3.2 公里，沿跑道）
闪动校园代跑.exe free --distance 3200 --pace 400 --cadence 170 --fence 0

# 指定账号
闪动校园代跑.exe --account 旧号 sun --distance 3200 --pace 400
```

**参数**：

| 参数 | 说明 |
|---|---|
| `--distance` | 目标距离（米）。阳光跑**学校最低 3000** |
| `--pace` | 配速（秒/公里）。400 = 6'40"，360 = 6'00" |
| `--cadence` | 步频（步/分钟），默认 180，建议 160-200 |
| `--fence` | 围栏序号（`info` 里列出的顺序，0 = 第一个） |

---

## 二、首次配置

工具读取同目录的 `config.json`。首次使用：

1. 复制 `config.example.json` 为 `config.json`
2. 手机 App 用 Stream/HttpCanary 抓一次任意请求，从请求头里拿：
   - `Authorization`（JWT，`eyJ...` 开头）
   - `satoken`（UUID 格式）
   - `deviceId`
3. 填入 `config.json`

> `satoken` 是会话 token，**有效期很短（1-2 小时）**。报 `1503 登录状态已失效` 时重新抓包替换即可。

### 多账号

`config.json` 支持多账号（`accounts` 字典 + `active` 默认号）：

```json
{
  "accounts": {
    "旧号": {"jwt": "eyJ...", "satoken": "d0600414-..."},
    "新号": {"jwt": "eyJ...", "satoken": "e8598e7d-..."}
  },
  "active": "旧号",
  "device_id": "...",
  ...
}
```

**切换方式**（三种任选）：

```bash
# 1. 命令行指定
闪动校园代跑.exe --account 旧号 info
闪动校园代跑.exe --account 旧号 sun --distance 3200 --pace 400

# 2. 启动器里输入账号名（双击 启动.bat，开头就提示）
# 3. 改 config.json 的 "active": "新号"
```

**加新号**：在 `accounts` 里加一项（名字 + jwt + satoken），保存即可。

---

## 三、项目结构

```
闪动校园代跑\
├── 闪动校园代跑.exe      ← 主程序（双击/命令行运行）
├── config.json           ← 你的配置（含账号凭证，勿外传）
├── config.example.json   ← 配置模板
├── shandong_runner.py    ← Python 源码（改逻辑时用）
├── README.md             ← 本文件
└── ReverseArchive\       ← 协议逆向参考代码（8.7.7，备查）
```

---

## 四、原理速览

| 层 | 说明 |
|---|---|
| **签名** | `sha256(body)` → 首尾 8 字符交换 → AES-256-CBC（密钥 `Z3MDTC9JATA1SSYB`，IV `01234ABCDEF56789`）→ base64 |
| **认证** | `Authorization`（JWT）+ `satoken`（Sa-Token 会话），缺一不可 |
| **响应** | 明文 JSON（简单）/ 加密（复杂，如记录列表） |

**阳光跑流程**：
```
plan/selectList → school/querySchoolFences → startSunRun_v2（拿 runRecordCode + 打卡点）
→ uploadRunRecord（轨迹）→ uploadPassPoint（打卡，带 clockTime）
→ uploadStrideRecord（步频，逐段实时上传）→ uploadPaceRecord（配速）
→ finishSunRun_v2（结算，runImgRecord = MD5 校验）
```

**自由跑流程**：`startFreeRun` → `finishFreeRun`（一次性带轨迹/步频/配速）。

---

## 五、已实现的真实性优化

- **轨迹**：沿田径场跑道（围栏多边形内缩 72%，约 145×81 米），不是正圆
- **GPS 抖动**：坐标 ±0.6 米、速度 ±0.28 m/s、时间 ±250ms、精度 2-4 随机
- **步频波动**：基础 ±22，中途偶发掉速（45%-75%），末尾减速（30%-55%）
- **打卡时间**：按轨迹经过顺序递增（clockTime）
- **步频上传**：阳光跑改为**逐段实时上传**（曲线才能画出来）

---

## 六、常见返回码

| code | 含义 | 处理 |
|---|---|---|
| `0` | 成功 | 看 `data.status`：1 = 有效成绩 |
| `1503` | 登录失效 | satoken 过期，重新抓包 |
| `2030` | 阳光跑达日上限 | 今天跑过了，明天再试 |
| `1002` | 缺 timestamp | 工具已自动带 |
| `1112` | 网络异常 | 检查 fenceCode |

`finishSunRun_v2` 返回 `alertTip: 未完成学校规定最低里程` 时，把 `--distance` 调到 3000 以上。
