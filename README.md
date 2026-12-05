# Who Powers My Arch

运行于 Arch Linux 的个人软件生态分析工具。复用本地包依赖图和软件包重要性，将权重映射到项目与人物，回答 **Who are the people behind my Arch Linux installation?**

当前支持分层贡献归属：Package → Project → Person / Collective / Organization，并保留各层的未细分余量。Python 标准库负责采集/分析，SQLite 保存原始响应、身份、关系和历史分析；原生 HTML/CSS/JavaScript 输出离线报告。运行时没有第三方 Python 或前端依赖，无需 root，不安装、删除或升级系统包，不执行远程 PKGBUILD。

## 快速使用

需要 Python 3.11+；本地采集还需要 Arch 的 libalpm 和可读的 pacman 数据库。无需安装依赖，在项目目录运行：

```bash
python -m arch_power collect local
python -m arch_power collect arch
python -m arch_power collect upstream --max-projects 10 --max-pages 3 --max-requests 45
python -m arch_power analyze
python -m arch_power report
xdg-open reports/index.html
```

`reports/index.html` 默认展示分层混合主体榜；原有个人、Arch 维护者、打包者、上游项目候选榜都可独立切换。页面保持简洁：两项统计、四个滑块、角色/算法选择、搜索、排序、过滤和分页。点击人物可打开影响范围详情，展开身份、项目、贡献分配、依赖路径和来源。点击“数据覆盖率”查看未知权重和优先补充项目。

```bash
# 保留第一版软件包榜，也可在页面下拉框中切换。
python -m arch_power report --view packages --output reports/packages.html

# 独立的虚构 UI 演示；从不进入实际采集数据库。
python -m arch_power report --demo
```

报告是自包含文件，可通过 `file://` 打开，不需要服务、CDN、网络或构建步骤。头部人物数是当前证据下识别的**账号/邮箱身份数**，未确定的跨平台身份保留独立记录，不能当作精确去重后的自然人人数。

## 人物头像

人物名字旁显示圆形头像。有 API 提供的公开 `avatar_url` 时按稳定账号 ID 匹配，不通过相同姓名猜测；没有公开头像时显示姓名缩写占位。GitLab 作者邮箱、Arch username 等未取得头像的身份不会被强行绑定到 GitHub 用户。

```bash
# 先有一次人物分析，再按重要性缓存最多 30 个公开头像。
python -m arch_power collect avatars --limit 30 --max-requests 30
python -m arch_power analyze
python -m arch_power report
```

头像保存到 SQLite 并以 data URL 嵌入报告。打开 HTML 不请求头像服务；支持 PNG/JPEG/GIF/WebP，拒绝 SVG/HTML 和超过 256 KB 的图片。来源和采集时间可在人物详情查看。未缓存的头像使用缩写占位。

## 角色和来源边界

| 角色 | 事实来源 | 不作的推断 |
| --- | --- | --- |
| Packager | 本地安装版本的 packager 字符串 | 不当作当前 Arch 维护者 |
| Package Maintainer | 当前 Arch 官方 API maintainers | 不当作历史安装版本的维护者 |
| Packaging Contributor | Arch GitLab 打包仓库贡献记录 | 不当作上游贡献者 |
| Upstream Author | 明确的 AUTHORS/官方作者记录 | 不把仓库 owner 当作者 |
| Upstream Maintainer | 明确的官方维护名单/有来源的手动映射 | 不把最后提交者当维护者 |
| Upstream Contributor | 公开 API 或显式启用的 Git 统计 | 不把 commit 数量当真实贡献价值 |

不同角色有独立榜单和完整权重池，不能把它们相加为一个“总贡献”。一个身份可有多个角色。没有明确来源时保存 unknown，不用演示人物填补实际榜单。

## 网络、缓存和增量采集

Arch 采集下载**完整公开目录**并在本地匹配，不向服务器提交本机包列表。当前接口：`https://archlinux.org/api/v1/packages/search/?page=N`。旧 `/packages/search/json/` 已返回 Deprecation 标记，因此使用新的官方 API。

网络客户端仅执行 GET：每主机约 1 次/秒，固定串行并发上限 1，默认超时 15 秒，5xx/连接失败最多重试 2 次并指数退避。403 权限错误不盲目重试；429 和明确的限流 403 暂停对应主机，其他主机继续。请求次数由 `--max-requests` 限制，不会长时间等待配额重置。

成功响应、ETag、分页头、SHA256 和采集时间持久化；缓存默认有效 24 小时，304 仅更新验证时间，保留原始采集时间。每页独立缓存，中断后同一命令复用成功页。`--max-pages` 是**每项目总页数上限**；要扩展已截断的大项目，应提高该参数。完整只表示所用 API/分支/时间范围内分页完成，不表示项目所有历史工作都被观测。

```bash
# 同样命令复用缓存；按缺失数据优先扩展。
python -m arch_power collect upstream --priority missing --max-projects 50 --max-requests 45

# 缺失、部分、重要性、最旧数据四种优先级。
python -m arch_power collect upstream --priority partial --max-pages 20
python -m arch_power collect upstream --priority importance
python -m arch_power collect upstream --priority stale --refresh

# 指定单个已关联的项目。
python -m arch_power collect upstream --project https://github.com/google/brotli --max-pages 10

# 离线重放缓存 / 离线重新分析。
python -m arch_power collect upstream --offline
python -m arch_power analyze

# 只在本地识别全部项目，不请求网络。
python -m arch_power collect upstream --discover-only

# Arch 打包仓库按 pkgbase 去重，默认只抓最重要的 3 个；目录页可复用缓存。
python -m arch_power collect arch --packaging-limit 10 --max-requests 80
```

预算耗尽会记录为 partial；项目失败记录原因，不伪装成空贡献者。单个失败不终止其他项目，数据库/输入损坏等全局错误仍返回非零状态。`status` 可查看 complete/partial/failed/running 状态和历史行数。

可通过环境变量提供 Token：

- `ARCH_POWER_GITHUB_TOKEN` 或 `GITHUB_TOKEN`：只发往 `api.github.com`。
- `ARCH_POWER_GITLAB_TOKEN` 或 `GITLAB_TOKEN`：只发往 `ARCH_POWER_GITLAB_TOKEN_HOST` 指定主机，默认 `gitlab.com`。

Token 不进入数据库、日志、HTML 或配置文件；跨主机重定向移除认证头，不接受包含认证参数的 URL。请勿把 Token 写入 JSON。

## 上游项目识别

支持 GitHub、GitLab.com、GNOME GitLab、Freedesktop GitLab、Arch GitLab 的仓库 URL，规范化 `.git`、大小写（GitHub）、wiki/tree 子路径，并根据 API 返回的规范地址处理重定向。源码 URL 可来自 Arch 元数据、PKGBUILD 静态 source 字面量或手动配置。

**普通项目主页不会自动当作源码仓库。** 主页可能是 GNU、BSD、X.Org 等门户；只知道主页时，按 pkgbase 建立待确认项目，不因共享同一个门户就合并不同项目。不同二进制包只有匹配到同一仓库/明确映射时，才合并到同一规范项目。原始主页、识别依据、仓库种类和失败原因保留。

GitHub API 可确认的 fork 和 mirror 会标注；默认不分配其权重，除非明确配置 `allow_fork`/`allow_mirror`。普通 metadata URL 只能说明“Arch 元数据列出的仓库”，不是对所有镜像/文档仓库关系的自动认证。非标准主页、动态 shell 源码地址和独立基础设施需要本地映射。

`examples/real-projects.json` 提供公开项目的配置示例，不代表本机安装清单：libxcrypt 的官方 README 明确列出的维护者，以及 libverto 的 AUTHORS。维护者/作者信息作为角色补充，不覆盖已有完整贡献统计。不仅凭姓名将这些记录合并到 GitHub 用户。

```bash
python -m arch_power collect upstream --config examples/real-projects.json --project https://github.com/besser82/libxcrypt
```

配置示例（以下姓名/地址为格式示例，不是自动认可的数据）：

```json
{
  "projects": {
    "package-or-pkgbase": {
      "repository": "https://git.example.org/project.git",
      "repository_kind": "official_source",
      "homepage": "https://example.org/project",
      "local_git": "/path/to/existing/repository",
      "files": [{"url": "https://example.org/AUTHORS", "role": "upstream_author"}],
      "maintainers_complete": false,
      "contributors_complete": false,
      "people": [
        {"identity": "manual:project-person-1", "name": "Documented maintainer", "roles": ["upstream_maintainer"]}
      ]
    }
  },
  "identities": [
    {"canonical": "github_id:123", "aliases": ["git_email:person@example.org"], "name": "Explicitly verified person"}
  ],
  "mailmap_files": ["/path/to/.mailmap"]
}
```

`roster_source` 和 `evidence_text` 可要求公开原文仍包含维护声明。只有明确声明名单覆盖完整，才设置 `maintainers_complete`/`contributors_complete`；否则相应权重保留 Unknown。手动项目键可为包名、pkgbase 或原始 URL；`project_key` 可显式归并只有主页的多个包。

## 其他贡献来源与 Git

统一 `UpstreamCollector` 接口输出带来源/范围/完整度的 `UpstreamResult` 和 `Contributor`：

- GitHub/GitLab：公开 API 全分页、明确机器人过滤、账号 ID 或作者邮箱身份。全量 API 不提供的首次/最近贡献时间标 unknown。
- AUTHORS/CONTRIBUTORS/MAINTAINERS/官方名单：通过配置指定 URL/角色；当前文本解析器只接受明确的 `Name <email>` 或 `M: Name <email>` 行。自由格式段落、机构和名字列表不猜测，需手动补充。MAINTAINERS 的子系统范围不能默认理解为整个项目。
- 手动数据：支持公开主页、角色、commits、first/last dates 和 recent counts；来源为手动配置及可核验的公开原文。
- 通用 Git：默认只读显式指定的 `local_git`。使用 Git mailmap 的作者身份、数量和首次/最近作者日期；浅克隆不会标成完整统计。

只有明确启用才会下载 Git 历史：

```bash
python -m arch_power collect upstream --config mapping.json --project https://git.example.org/project.git --deep-git
```

`--deep-git` 必须绑定单个项目；通过 bare + blob filter 获取历史，不 checkout、不跑 hooks、不执行源码；可能仍下载大量提交元数据，不默认用于 Linux/LLVM/Chromium。通用 Git 的统计范围是默认 HEAD 可达作者历史，不是所有分支和非代码贡献。配置已有本地仓库时不会更新/修改该仓库。

## 身份映射

全局 Person 保留独立的 `github_id`、`arch_username`、`git_email` 和手动身份。Git 邮箱只证明提交元数据里的声明，不等同于平台验证账号。不会按相同姓名合并。无法确定身份时保留独立记录。

```bash
python -m arch_power identity import --config mapping.json
python -m arch_power identity import --mailmap /path/to/.mailmap
python -m arch_power identity list
python -m arch_power identity revoke --mapping-id 1
python -m arch_power analyze
```

身份映射是带来源和生效状态的覆盖层，不删除原始别名/贡献，不移动历史事实。支持撤销；循环映射在事务中拒绝。邮箱映射来自 mailmap 的明确邮箱对，名字修正规则不会被误用为全局人物合并。旧 HTML/历史分析仍保留生成时的身份视图。

## 权重模型

完全复用第一版的四项指标及归一化：每个二进制包 `package_count=1`，直接反向依赖、间接反向可达数和 PageRank 分别除以当前图最大值；最大值为零则为零。包分数为 `sum(normalized_i * weight_i) / sum(weight_i)`。

默认 Balanced 权重 15/20/30/35；CLI 还支持 Package Count、Dependency Impact、PageRank、Personal Usage，显式安装倍数、使用频率和 Personalized PageRank。页面滑块和预设只重新组合已计算指标，不重新计算个性化图；更改 teleport/可选依赖需重新 `analyze`。

人物分析按以下顺序：

1. 把包的四项归一化指标质量映射到项目；同一个包若明确关联多个项目，平均拆分；多个包对应同一个项目，累加它们实际承担的包权重。
2. 只采集/关联一次项目贡献者名单，按选定策略分配项目池，不因为 split packages 再复制一个完整项目池。
3. 每种角色、策略分别验证：**已分配的指标质量 + Unknown = 所有纳入包的指标质量**。
4. 人物 HTML 分数是当前角色/策略内的系统权重百分比；已知人物分数加 Unknown 合计 100%。这只是展示单位的统一缩放，不改变原包分数到人物的排序映射。

| 策略 | 分配规则 | 缺失/不完整处理 |
| --- | --- | --- |
| Equal Share | 完整名单按唯一身份均分 | 未知身份保留份额；截断名单不分配 |
| Commit Share | 完整 API/Git 统计按 commit 比例 | 无法确认分母或缺少 count 则保留 Unknown |
| Recent Contribution | 指定时间窗内的完整贡献数比例 | 时间窗不匹配或分页截断则 Unknown |
| Maintainer Share | 明确且完整的维护者名单均分 | 不以提交数量猜维护者；不完整则 Unknown |

Arch packager 按本地包记录分配；Arch current maintainer 按官方维护者列表均分。Packaging Contributor 单独按打包历史统计分配。上游维护者榜始终使用维护角色，和上游代码贡献者榜分开。commit 只作统计代理，不能解释为真实贡献价值。

Recent Contribution 先采集指定时间窗，再离线分析：

```bash
python -m arch_power collect upstream --project https://github.com/google/brotli --since 2025-12-05 --until 2026-12-05 --max-pages 20
python -m arch_power analyze --allocation recent --since 2025-12-05 --until 2026-12-05
```

API 时间过滤和作者日期可能不同；报告记录实际范围和统计方法。全历史 API 不会凭空产生 recent count。所有日期缺失时显示 unknown。

## 分层贡献归属

原个人榜中的 `unknown_metrics` 表示“该角色/策略下尚未分配”，不能直接当作系统全局 Unknown。新模型保留原有个人份额，并把剩余指标质量放在可确认的最高层级：

| 类型/边界 | 混合榜计入的内容 |
| --- | --- |
| Person | 原有可靠的个人分配份额 |
| Organization | 有明确证据、合理比例且不与个人重复的组织份额 |
| Collective / Project Residual | 已识别项目尚未细分到个人或组织的余量 |
| Package Residual | 上游项目仍无法确认的具体软件包权重 |
| Unknown | 无法锚定到任何已知层级的权重；不能拿它代替前述余量 |

数据库中的贡献主体类型为 Person、Collective、Organization、Unknown。Package Residual 是已知软件包的边界记录，不是新造的开发者主体。当前输入的每份有效评分都锚定一个已知软件包，因此真正 Unknown 可以为零；这**不表示个人贡献采集完整**。未纳入评分的软件包另计软件包数据覆盖率，不进入权重分母。

项目身份以已声明的源码仓库、带证据的显式项目映射或项目级公开贡献来源确认。只有 pkgbase/主页的占位项目不自动升级为已识别项目，也不因为缺少 GitHub/GitLab 支持就否定明确的独立项目身份。`project_identity` 可独立于源码托管平台提供名称、稳定 key、依据和来源 URL。

每个已识别项目、每个分配策略、每项基础指标都验证：

```text
Project Weight = Person Weight + Organization Weight + Project Residual
System Weight = Person + Organization + Project Residual + Package Residual + Unknown
```

混合榜仅使用互斥账本：个人/组织份额只出现一次，项目集体只出现余量。Project Leaderboard 和 Project Leadership Leaderboard 是独立视角，允许展示完整项目重要性，但它们不输入混合账本，不能与混合榜相加。领导者榜只使用明确的创始人、维护者或核心维护者角色；作者不自动等于创始人，仓库 owner、普通代码贡献者和资助者不自动成为领导者。

组织份额没有默认推断规则。手动证据须有稳定组织 ID、明确 `code_contributor` 角色、来源 URL、分配依据、唯一贡献记录 key 和 `non_overlapping=true` 声明。资助、雇佣、基金会、所有者关系可单独记录，但不会自动产生贡献份额。声明的 `project_share` 是项目总量的绝对比例，**只能从已有个人分配后的余量中扣除**。如果同一范围的组织声明合计超过余量，则全部保留为未应用声明并给出诊断，不采用先到先得，也不从个人份额偷偷扣减。时间窗不匹配的声明不应用。

配置结构见 `examples/layered-mapping.json`；其中名称、URL、份额均为明确标注的虚构格式示例，不能直接当作真实证据。将映射键改为实际包名/pkgbase、补充可核验依据后，通过现有配置入口导入即可离线应用：

```bash
python -m arch_power collect upstream --discover-only --config mapping.json
python -m arch_power analyze
python -m arch_power report --view mixed
python -m arch_power report --view project_leaderboard --output reports/projects.html
```

`organizations: []` 显式停用该项目先前的组织关系和分配声明；历史证据及已生成的分析结果保留。个人角色输入增加 `project_founder`、`core_maintainer` 和 `repository_owner`，无需变更现有采集器接口。

项目详情按需展开 Packages、Maintainers / Leadership、Contributors、Organizations、Unattributed Residual 和分配证据；个人详情可以进入相关项目。覆盖率单列软件包数据、项目识别、个人权重、组织权重、项目余量、软件包余量和真正 Unknown。界面修改指标权重时，它们与榜单同时更新，不把集体归属视为个人采集成功。

分析结果包含旧个人模型与新分层模型的比较，并分别验证每个个人的份额及项目总量。真实本机比较文件只留在已忽略的 `reports/`，不写入 README、示例或提交记录。旧分析可以继续打开；要查看新增分层视图需生成新分析，不覆写历史评分。

## 第一版本地图规则

- 本地 desc 是安装版本和依赖事实来源，同步数据库绝不覆写本地版本。
- 官方来源采用保守规则：name/version/arch/packager/builddate/size 与白名单官方同步缓存一致才纳入；其余保留 unknown，不直接判断为 AUR。依赖本地官方缓存可信，**不是密码学安装来源证明**。
- 采集优先用 `alpm_find_satisfier` 匹配版本、epoch 和 provides，保留所有已安装候选。A → B 表示 A 声明依赖 B；多 provider 是可能边，不是实际加载记录。
- 默认仅必需运行时依赖。可选依赖单独存储，`--include-optional` 时加入已安装候选；不混入构建依赖。
- BFS 使用 visited 集合消除循环和重复路径；间接反向可达包含直接反向依赖，排除自身。依赖深度为最远可达包的最短距离。
- 不能确认来源的 provider 是依赖边界，不创建假节点、不穿越排除包继续传播。
- 人物影响范围为关联包及其反向可达集合并集；直接/间接集合去重，比例分母是纳入图的包。多个 provider 可能高估，永远不执行真实移除事务。

## 数据库与模块

所有扩展都是新增表，保留第一版快照。`schema_version` 记录 1、2、3；历史分析绑定原快照、评分参数和冻结的人物结果，后续采集/身份修正不会重写它们。

| 模块 | 职责 |
| --- | --- |
| local / alpm / dependencies | 本地读取、ALPM、provider 和来源边界 |
| graph / scoring / analysis | 第一版图指标与包评分 |
| network | GET-only 客户端、缓存、限流、预算和失败记录 |
| arch_collector | 当前 Arch 元数据、静态 PKGBUILD、打包贡献者 |
| upstream / extra_sources | 规范项目识别、统一接口、API/文件/手动/Git 来源 |
| identity / people_store | 稳定身份、可撤销映射、来源关系 |
| people_analysis | 原有个人/角色榜、项目池、人物依赖影响 |
| entities / attribution | 主体类型与角色证据、非重叠组织声明、分层守恒账本 |
| report / web/report.html | 安全序列化、原生离线页面与详情 |

原有 `packages/package_dependencies/snapshots/data_sources/collection_status/analysis_runs/package_metrics` 保留。扩展/启用 `projects/people/person_aliases/package_projects/person_packages/person_projects`；新增 `contributions`、`remote_packages`、`packaging_records`、`upstream_collections`、`http_cache`、`raw_documents`、`network_requests`、`project_attempts`、`project_discovery`、`project_aliases`、`identity_mappings`、`excluded_accounts`、`contributor_analyses`、`avatar_candidates`、`person_avatars`。分层扩展新增 `contribution_entities`、`entity_projects`、`organization_allocations` 和 `entity_allocations`，不重建旧表。

HTTP 原文按 source ID 保留，当前页缓存和历史原文分开；人物统计记录范围、首次/最近贡献、采集时间和完整度。Token 不存入这些表。HTML 对重复证据使用可还原的 JSON 引用结构以减少文件体积；没有网络或第三方库。

## 验证与当前限制

```bash
python -m unittest discover -s tests -v
python examples/make_fixture_report.py
```

目前 47 项测试覆盖第一版回归、API 分页、缓存/中断恢复、项目去重、身份撤销/循环拒绝、mailmap、split 包权重守恒、四种贡献分配、Unknown 份额、作者角色补充、通用 Git、时间窗、Token 主机边界、头像缓存/格式拒绝及 HTML 注入。前端另有可选 jsdom 冒烟测试 `tests/report_ui.cjs`（开发环境依赖，不影响运行时）。实际使用环境已有 Qt WebEngine 检查桌面、390px 手机、角色切换、原生详情、Esc/焦点恢复和覆盖率。

数据覆盖率取决于运行者实际采集的项目与来源，应以本地报告中的数量覆盖率和权重覆盖率为准。只知道部分贡献者时，不能据此声称已找出整套系统中最重要的开发者；未能可靠分配的权重始终保留 Unknown。

已知限制：部分上游 API 可能因访问控制或限流拒绝请求；大项目默认分页上限会截断；默认不克隆大型 Git 历史；动态 PKGBUILD、自由格式名单和主页到仓库关系无法通用解析；API full-page completion 不涵盖非代码贡献、其他分支或不可见历史。具体错误、重要未分配项目和请求成功率仅在本地报告中查看。

## Git 与本地数据

仓库只发布源码、测试和明确标注的示例，不发布本机软件包清单、依赖网络、真实人物排行、数据库、头像缓存或运行验证快照。`reports/`、`data/`、SQLite 文件、缓存、导出目录和本地身份/使用频率配置均在 `.gitignore` 中排除。本地文件仍然可以正常生成和使用。

README 中的项目名、身份和配置值是公开资料或格式示例，不是运行者的系统清单。示例报告可用 `python -m arch_power report --demo` 重新生成，无需把生成文件提交。

为当前克隆启用提交检查：

```bash
git config --local core.hooksPath .githooks
```

提交钩子检查暂存区，阻止把数据目录、数据库、敏感本地配置及改名导出的 HTML 报告加入提交。钩子与忽略规则不修改 `user.name`、`user.email` 或作者身份；新克隆需自行启用。推送前可用 `git diff --cached --name-only` 检查文件范围。

前端冒烟测试读取本地生成的 DEMO 和真实报告，需先执行相应的 `report` 命令；这些输入不随源码仓库分发，不应为运行测试而重新跟踪它们。

接口依据：[Arch OpenAPI](https://archlinux.org/api/openapi.json)、[ALPM desc](https://man.archlinux.org/man/alpm-db-desc.5.en)、[ALPM dependency API](https://man.archlinux.org/man/libalpm_depends.3.en)、[GitHub repository contributors](https://docs.github.com/en/rest/repos/repos#list-repository-contributors)、[GitLab repository contributors](https://docs.gitlab.com/api/repositories/#get-repository-contributors)。
