# <img src="https://cdn.jsdelivr.net/gh/Oaklight/llm-rosetta-ext-argonne@main/packages/argo/assets/argo.svg" alt="Argo logo" height="40"> argo

[English](README_en.md) | 中文

面向 [llm-rosetta](https://github.com/Oaklight/llm-rosetta) 的 Argo (Argonne) provider shim,以**扩展**(`llm_rosetta_ext.argo`)形式交付,另附 `llm-rosetta argo tunnel` SSH 隧道命令,用于从网络外部访问该端点。

`argo--*` shim 已在 0.14.0 中移出 llm-rosetta core([#666](https://github.com/Oaklight/llm-rosetta/issues/666));本扩展现在是它们唯一的来源。安装后,现有的 provider 条目保持原名(见*安装*)。

隧道的说明见[隧道](#隧道-llm-rosetta-argo-tunnel)。

## Shims

| Shim | Base | Endpoint |
|:---|:---|:---|
| `argo--chat_completions` | `chat_completions` | `https://apps.inside.anl.gov/argoapi/v1` |
| `argo--messages` | `messages` | `https://apps.inside.anl.gov/argoapi` |
| `argo--open_responses` | `open_responses` | `https://apps.inside.anl.gov/argoapi` |
| `argo--embeddings` | `openai` | `https://apps.inside.anl.gov/argoapi/v1/embeddings` |

每个 shim 都带有 Argo 专用的连接默认值、reasoning 配置、soft-error 模式,以及字段/schema 转换(Gemini-via-Argo 的特殊行为、模型 ID 映射)。

`argo--embeddings` 提供与 OpenAI 兼容的 embeddings lane,并把共享的 `/argoapi/v1/models` 目录过滤为它所服务的 embedding 模型。

三个面向 chat 的 shim 暴露同一目录的不同子集:chat 提供 OpenAI 和 Google 模型,messages 仅提供 Anthropic Claude,open_responses 仅提供 OpenAI。过滤逻辑位于 `model_utils.py`,因此管理面板不会在会拒绝某个模型的端点上提供该模型。

## 安装

```bash
pip install "git+https://github.com/Oaklight/llm-rosetta-ext-argonne@argo/v0.5.0#subdirectory=packages/argo"
# or, from a built wheel:
llm-rosetta ext install <wheel>
```

llm-rosetta 通过 `llm_rosetta.extensions` entry point 发现该扩展并注册 `argo--*` shim;应用代码中无需任何 import。

## 从 argo-proxy 迁移

`argo-proxy` 3.x 读取扁平的 `config.yaml`。本扩展提供把该部署迁移到网关上的命令:

```bash
llm-rosetta argo init    [--user NAME] [--models MODEL] [--proxy URL] [--output PATH] [--force]
llm-rosetta argo migrate [config.yaml] [--output PATH] [--force] [--proxy URL] [--print]
llm-rosetta argo config  [--path|--show|--edit] [PATH]
```

`init` 写入三个 chat provider 和 embeddings provider,默认不含任何模型;用 `--models` 指定一个,或在管理面板中添加模型。

`migrate` 读取 `config.yaml`(或旧的搜索路径),把每条 Argo lane 对应的一个 provider、它能确定名称的模型,以及本包的 `extensions.install` 声明,合并到网关唯一的 `<ROOT>/config.jsonc`(权限 0600)中。其他厂商、模型以及网关自身的 `server` 段都会保留;不存在单独的 Argo 文件。合并会重写该文件,因此现有配置中的注释不会保留。`--force` 会替换配置而不是合并。随后它会打印 `llm-rosetta-gateway` 命令。`--proxy` 会把隧道的 `socks5://...` URL 写入每个 provider,`--print` 只渲染文档而不写入。模型列表不在旧文件中:首次启动后,使用管理面板的 **Fetch models**。

`config` 打印该配置中属于 Argo 的子集,`--path` 打印它所在的位置,`--edit` 在 `$EDITOR` 中打开共享配置。

旧的 `argo-proxy` 命令在 4.0 中不再作为服务器运行:它会打印上述步骤,仅在给出 `--run` 时才运行网关。

## 用法

```python
from llm_rosetta.shims import get_shim

shim = get_shim("argo--chat_completions")   # requires ARGO_API_KEY in the environment
print(shim.connection.base_url)
```

0.14 之前的写法 `argo--openai_chat`、`argo--openai_responses` 和 `argo--anthropic` 不再解析为 shim:本包只注册规范名称。它们仍作为拼写映射保留在 llm-rosetta 中,因此旧配置会先被规范化,然后得到指向本包的错误。请把写法更新为上面的规范名称。

## 隧道 (`llm-rosetta argo tunnel`)

`apps.inside.anl.gov` 只在 Argonne 网络内部才能解析,而跳板机在每次新连接时都会要求 Duo MFA。`llm-rosetta argo tunnel` 命令负责处理这件事:一个已认证的 SSH master 连接,其上的一个 SOCKS5 转发,以及一个可供分支判断的状态。

```bash
llm-rosetta argo tunnel auth [username] --target homes.cels.anl.gov   # the one MFA prompt
llm-rosetta argo tunnel start                                      # publish the SOCKS forward
llm-rosetta argo tunnel proxy-url                                  # socks5://127.0.0.1:10801
```

同一个程序也提供为无需安装的单个独立文件(下文写作 `argo-tunnel`)。该文件由 `scripts/sync_argo_tunnel_script.py`(位于仓库根目录)从 `tunnel.py` 生成,两者不一致时测试会失败:

```bash
curl -fsSLO https://raw.githubusercontent.com/Oaklight/llm-rosetta-ext-argonne/main/scripts/argo-tunnel.py
python argo-tunnel.py auth [username] --target homes.cels.anl.gov
```

`auth` 在 ssh 自己的位置接受账户名,并接受 ssh 接受的其他所有参数:`--key/-i` 指定私钥,`--config/-F` 指定配置文件,`--jump/-J` 指定跳转。使用别名时,它会继承该配置段的用户、密钥和路由,因此 `llm-rosetta argo tunnel auth --target homes.cels.anl.gov` 不需要其他参数。

### 它连接到哪台机器

`--target` 是一个 **ssh 目标**,原样传给 ssh:

| `--target` | ssh 的行为 |
|---|---|
| `homes.cels.anl.gov` | 若存在匹配的 `~/.ssh/config` 配置段则使用它的 `HostName`、`Port`、`IdentityFile` 和 `ProxyJump` |
| `[username]@homes.cels.anl.gov` | 连接到该目标,与 `ssh [username]@homes.cels.anl.gov` 完全一致 |
| *(省略)* | 若存在映射到 `homes.cels.anl.gov` 的 `ssh_config` 别名则使用它;否则通过 `logins.cels.anl.gov` 构造 `homes.cels.anl.gov` |

指定目标时,除非你给出 `--jump`,否则不会传 `-J`:别名通常自带 `ProxyJump`,覆盖它会悄悄地用本工具的猜测替换你的路由。`--jump none` 表示直连。

`--user` 在**显式**目标上也会作为登录前缀应用,这正是 ssh 自己组成 `[username]@homes.cels.anl.gov` 的方式。若目标已带有不同的账户(`--user someone --target other@homes.cels.anl.gov`),则会被拒绝,而不是悄悄丢掉其中一个。没有 `--user` 时,别名保持不带用户名,因此该配置段自己的 `User` 生效。

完全没有给出目标时,`HostName` 为默认主机的单标签 `ssh_config` 别名(`Host homes` → `homes.cels.anl.gov`)优先于裸主机名——这个配置段带有账户、密钥和路由。

然后把 Argo provider 的 `proxy` 字段指向该 URL:

```jsonc
{
  "providers": {
    "argo": {
      "type": "argo--chat_completions",
      "proxy": "socks5://127.0.0.1:10801",
      "api_key": "<your ANL username>"
    }
  }
}
```

`base_url` 保持为 `https://apps.inside.anl.gov/argoapi/v1`——这是**动态**(SOCKS)转发,而不是本地 `-L` 转发,因此 shim 声明的主机名就是 TLS 证书所校验的主机名。本地转发会在 `127.0.0.1` 上应答,导致校验失败。

### Docker 部署

在 Docker 主机上运行隧道,而不是在网关容器内。容器无法使用主机的 `127.0.0.1`,而隧道需要主机的 SSH 密钥和用于 Duo 的交互式终端。

隧道不需要安装 `llm-rosetta` 或本扩展。使用下面任一形式;二者写入相同的隧道 profile,接受相同的选项。

网关必须连接到主机默认路由上的地址。管理面板在 Network Diagnostics 下把它显示为 **Host IP**。对于 Linux 默认 bridge,可从 Docker 读取同一个值:

```bash
HOST_IP=$(docker network inspect bridge \
  --format '{{(index .IPAM.Config 0).Gateway}}')
```

在主机上认证,并把转发绑定到该地址。

安装了扩展时:

```bash
llm-rosetta argo tunnel auth [username] \
  --target homes.cels.anl.gov \
  --bind "$HOST_IP"
llm-rosetta argo tunnel proxy-url
```

没有 `llm-rosetta` 时,使用独立文件:

```bash
curl -fsSLO https://raw.githubusercontent.com/Oaklight/llm-rosetta-ext-argonne/main/scripts/argo-tunnel.py
python argo-tunnel.py auth [username] \
  --target homes.cels.anl.gov \
  --bind "$HOST_IP"
python argo-tunnel.py proxy-url
```

独立文件需要 Python 3.10+ 和 `ssh`;它只导入标准库。

`auth` 把 `--bind` 存入隧道 profile;之后的 `start`、`status` 和 `stop` 会复用它。如果网关使用的是 Compose 网络而不是默认 bridge,请使用 Network Diagnostics 中的 Host IP;它的网关通常是另一个 `172.x.0.1` 地址。

把 provider 的 proxy 设为打印出的 URL:

```jsonc
"proxy": "socks5://172.17.0.1:10801"
```

不要在容器中使用 `socks5://127.0.0.1:10801`。exchange 把非 loopback 的 proxy 视为远程,不会探测它,因此请在主机上检查转发:

```bash
llm-rosetta argo tunnel status
# or, without the CLI:
python argo-tunnel.py status
```

在带 ufw 的 Linux 主机上,允许 Docker bridge 地址范围访问该端口:

```bash
sudo ufw allow from 172.16.0.0/12 to any port 10801 proto tcp \
  comment 'Argo SOCKS for Docker'
```

对于 Docker Desktop,在 provider 条目中使用 `socks5://host.docker.internal:10801`。隧道必须监听 Docker Desktop 能够访问的地址;如果默认的 loopback 绑定不可达,请绑定到主机接口地址并改用该地址。

如果网关可以使用 host 网络,就能省去地址转换:

```bash
docker run --network host \
  -v /path/to/config:/config \
  oaklight/llm-rosetta-gateway
```

保持隧道默认的 `127.0.0.1:10801`,并把 provider 的 proxy 设为 `socks5://127.0.0.1:10801`。host 网络在 Linux 版 Docker Engine 上可用,在启用该功能的 Docker Desktop 4.34+ 上也可用。使用 Compose 时,设置 `network_mode: host` 并移除 `ports`。

### 管理面板显示什么

shim 在其厂商 manifest 旁附带一个 `auth.py` exchange,因此 Auth 标签页为它提供了凭据区域,而不只是一个密钥输入框:

| 面板状态 | 含义 | exchange 检查了什么 |
|---|---|---|
| Connected | 已设置账户名且隧道有响应 | 对该条目的 SOCKS `proxy` 做一次 loopback 连接 |
| Needs sign-in | 已声明 proxy 但没有任何监听 | 同一次连接,被拒绝——消息会指出该 URL 和 `llm-rosetta argo tunnel auth` |
| Failing | 未配置账户名 | 消息提示把 ANL 用户名填入密钥字段 |

exchange 声明了 `consumes_key`:你的 ANL 用户名**就是**凭据,因此密钥字段保留,不会成为铸造出的凭据之外的第二个机密。它从不启动、停止或修复隧道——网关没有终端,而 `auth` 会阻塞等待 Duo——并且不存储任何记录,因此不提供安装/登出操作。没有 `proxy` 的部署(主机已在网络内部)不会被要求使用隧道。

### 命令

| 命令 | 作用 | 是否提示 |
|---|---|---|
| `auth` | 打开 master 连接(`ssh -M -N -f`),然后添加转发;复用存活的 master 而不提示;若转发失败则回滚它创建的 master;除非传入 `--no-daemon`,否则启动 supervisor 守护进程 | 是,仅一次 |
| `start` | 向运行中的 master 添加转发(`ssh -O forward -D`);幂等 | 否 |
| `stop` | 停止 supervisor 守护进程,然后取消转发;master 保持已认证状态 | 否 |
| `status` | 打印 `forwarding` / `idle` / `wedged` / `absent`;仅 `forwarding` 时退出码为 0 | 否 |
| `logout` | 停止 supervisor 守护进程,然后丢弃 master 及其上的所有转发 | 否 |
| `proxy-url` | 打印要粘贴到 provider 配置中的 URL | 否 |

`auth` 默认启动一个分离的 supervisor 进程。它的循环每 30 秒检查一次 master,如果 master 仍已认证但转发已掉线,就重新添加转发。当 master 缺失或 wedged 时,以及连续三次检查失败后,它会退出而不是提示。给 `auth` 传入 `--no-daemon` 可跳过它。supervisor 日志位于隧道数据目录下的 `tunnel/supervisor.log`(设置了 `--state-dir` 时为 `<state-dir>/tunnel/supervisor.log`)。`stop` 和 `logout` 会通过 Linux 上的 `/proc` 或 macOS/BSD 上的 `ps` 校验已记录 supervisor 的命令行;两者都无法证明时,它们拒绝向该 pid 发送信号。

`status --json` 以单个对象打印相同的状态,供启动器使用:

```json
{"state": "forwarding", "proxy_url": "socks5://127.0.0.1:10801",
 "socket": "/home/user/.config/llm-rosetta-gateway/tunnel/ssh-1a2b3c4d5e6f",
 "target": "homes.cels.anl.gov", "jump": "[username]@logins.cels.anl.gov"}
```

### socket 的位置及其存活时间

CLI 通过 `ssh -G` 读取生效的 SSH 配置。对于存活时间,`--control-persist` 优先于 `ARGO_TUNNEL_CONTROL_PERSIST`,其次是 `ssh_config`,最后是默认值:

| | 你的 `ssh_config` 已设置 | 你传入了参数/环境变量 | 都没有 |
|---|---|---|---|
| socket | `ControlPath`——按原值使用 | `--state-dir` / `ARGO_TUNNEL_STATE_DIR`,或用 `--socket` / `ARGO_TUNNEL_SOCKET` 指定精确路径 | `$XDG_CONFIG_HOME/llm-rosetta-gateway/tunnel/ssh-<hash>`(否则 `~/.config/…`) |
| 存活时间 | `ControlPersist`——除非被覆盖否则使用 | `--control-persist` / `ARGO_TUNNEL_CONTROL_PERSIST` | `0`(无限期) |

`0` 表示 master 在最后一个会话结束后无限期保持存活。使用 `logout` 关闭它,或设置有限的存活时间,例如 `--control-persist 8h`。已存在的 master 保持它启动时的存活时间;重启它以应用新设置。SSH 或网络断开仍可能终止 master。

```bash
llm-rosetta argo tunnel status --json   # "socket" tells you which one is in play
```

三个值得了解的细节:

- **你已经配置的 `ControlMaster auto` 会被复用,而不是被绕开。**如果 `ssh_config` 指定了 `ControlPath`,那就是所用的 socket——自行发明 socket 的工具会在已认证的 master 就在那里时报告 `absent`。
- **`ControlPersist` 从最后一次*使用*开始计时,而不是从最后一次认证。**经过该转发的请求算作使用。实测:`ControlPersist=20s` 且在 t=12s 有流量时,master 在 t=33s 退出——截止时间随流量后移。持续使用时 master 不会过期;空闲的会过期。master 退出时仍在进行中的请求会失败;下一个请求需要再次 `start`,若 master 已不存在则需要 `auth`。
- **socket 路径有硬性长度限制**(`sun_path`,约 100 字节)。过深的 `$HOME` 会被悄悄截断;当它将使用的路径过长时,CLI 会停止并要求提供更短的 `--state-dir`,而不是猜测一个。
- **状态目录必须是 `0700`,并且以该权限创建。**不存在时会在首次使用时创建;已存在但权限更宽松的会被拒绝,并给出要运行的确切 `chmod 700 <dir>`。它绝不会被自动更改——恰好存放了其他内容的目录不归本工具收紧。

`--ssh-config FILE` 读取额外的 ssh 配置文件(ssh 仍会自行读取 `~/.ssh/config`)。

### 端口被占用时

已绑定的 `--port` 会在 `auth` 运行**之前**检查,因此冲突不会消耗 MFA 提示。消息会指出地址,并在操作系统能提供时指出占用它的进程:

```
error: SOCKS port 127.0.0.1:10801 is already in use by ssh (pid=2654558)
hint: Stop that listener. If it is an SSH master this tool no longer tracks,
      kill its pid; otherwise pick another port with --port.
```

处于监听状态的 SOCKS 服务器绝不被当作该转发属于本工具的证据:`status` 只对它记录过的转发报告 `forwarding`,当其他东西占用端口时报告 `wedged`。`llm-rosetta argo tunnel` 从不杀死监听者,也从不移除它没有创建的 socket。

`auth` 还会在 `ssh -O forward` 返回成功之后确认该端口确实在监听,否则会报告。

重新进入已有的隧道不算冲突。哪个转发属于哪个 socket 的记录以 socket 为键,更改 `--target` 或 `--config` 会移动 socket,而转发留在原处。这种情况下,`auth` 会请求 master 再次添加该转发——`ssh -O forward` 是幂等的——并回答 `forward already up`,而不是要求第二次 Duo 批准。

`auth` 在 ssh 的位置接受账户名(`auth [username]`)。该位置上的子命令名(`auth status`)会按名称被拒绝,否则它会被当作名为 `status` 的账户,并以登录错误失败。

`logout` 只关闭本工具能认领的 master。profile 是记录,但存活的 `ssh -M -S <our socket>` 是从进程表(通过 `/proc`,仅 Linux)读到的同一事实,因此丢失 profile 不会再让你无法关闭由 `llm-rosetta argo tunnel` 启动的 master。

### 配置

每个命令都接受 `--target`、`--key`、`--config`、`--proxy`、`--host`、`--jump`、`--user`、`--bind`、`--port`、`--control-persist` 和 `--state-dir`,可放在子命令之前或之后,并从环境中读取同名变量:`ARGO_TUNNEL_HOST`、`ARGO_TUNNEL_JUMP`、`ARGO_TUNNEL_USER`、`ARGO_TUNNEL_BIND`、`ARGO_TUNNEL_PORT`、`ARGO_TUNNEL_SOCKET` 和 `ARGO_TUNNEL_CONTROL_PERSIST`。`ARGO_TUNNEL_JUMP=none` 会去掉跳转,适用于已在网络内部的主机。

默认值是 Argonne 的一对主机:经 `logins.cels.anl.gov` 到 `homes.cels.anl.gov`,在 `127.0.0.1` 上使用端口 `10801`。

### 备注

- **只有 `auth` 会提示。**其他所有命令都以 `BatchMode=yes` 运行,因此启动器或 unit 文件得到的是失败,而不是挂起的进程。如果在 master 已存在时运行 `auth`,它会如实说明,而不是请求第二次批准。
- **`wedged` 是真实存在的状态。**不响应的 master(不同于从未存在的 master)需要先 `logout`;`start` 会拒绝它,而不是在失效的控制 socket 上转发。
- **两个目标需要两个 master。**控制 socket 路径由目标、跳板机和端口派生,因此第二个目标不会悄悄复用第一个的会话。
- **容器。**见 [Docker 部署](#docker-部署)。绝不要绑定 `0.0.0.0`:这里的 SOCKS5 没有认证。

## 要求

- Python >= 3.10
- `llm-rosetta >= 0.14.0.dev40`
- `llm-rosetta-gateway >= 0.14.1.dev3`,用于 `migrate`、`init` 和 `config`(它们读取 `gateway config show --json` 的 references,通过 `gateway paths --json` 解析默认配置路径,并通过 `gateway config apply --json` 写入)
- 请求时环境中有 `ARGO_API_KEY`(或 provider 条目的 `api_key`:ANL 账户名)
- 对于隧道:`PATH` 中有 `ssh`,以及一个能通过 `logins.cels.anl.gov` 到达 `homes.cels.anl.gov` 的 SSH 账户。隧道本身不需要 `llm-rosetta`:`tunnel.py` 只导入标准库。

## 测试

```bash
python -m pytest packages/argo/tests
```

## 实机验证

旧 README 中没有保留带日期的实机验证记录。provider 文件带有这些说明:Anthropic thinking 矩阵于 2026-09-28 探测(`llm/messages/provider.yaml`),Responses echo 字段于 2026-10-12 实机验证,issue #899(`llm/open_responses/provider.yaml`)。

## 许可证

MIT — 见 [LICENSE](LICENSE)。
