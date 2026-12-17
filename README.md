# zvcs

一个基于 **Zip + SQLite** 的轻量本地版本管理工具（Python MVP）。

`zvcs` 把文件内容按“内容哈希”存进 Zip 对象包，把提交/清单/引用等元数据存进 SQLite，适合用来管理代码、配置和二进制资源的本地版本快照。

## 亮点

- 本地仓库初始化与快照管理：`init` / `add` / `commit` / `status` / `log` / `diff` / `checkout`
- 分支与标签：`branch` / `tag`
- 仓库完整性校验：`verify`
- 内容寻址去重：相同内容只存一份
- 纯文本与二进制文件统一纳入版本控制
- 存储结构简单透明：SQLite + Zip，便于理解与排查

> **重点优势（Gitee 免费账户场景）**  
> **用 `zvcs` 管理的项目，可以在 Gitee 免费账户上变相实现类似 Git LFS 的大文件/二进制版本管理效果。**  
> Gitee 免费用户不支持推送 Git LFS；而 `zvcs` 会把文件的**完整版本内容**保存为仓库内的普通 Zip 对象包（`.zvcs/objects/packs/*.zip`）和普通 SQLite 元数据文件（`.zvcs/repo.db`），不依赖 Git LFS 指针和 LFS 服务。  
> 这意味着：在不使用 Git LFS 的前提下，你仍然可以用 `zvcs` 对图片、安装包、模型文件、音视频、可执行文件等二进制资源做版本快照，并将 `.zvcs` 目录作为普通文件一起纳入项目分发/同步流程（实际是否可推送仍受平台普通仓库的文件/仓库大小限制约束）。

## 快速开始

```bash
# 在当前项目目录初始化
python -m zvcs init

# 暂存文件
python -m zvcs add .

# 提交快照
python -m zvcs commit -m "init" --author "You <you@example.com>"

# 查看状态 / 历史
python -m zvcs status
python -m zvcs log
```

也可以安装后使用：

```bash
pip install -e .
zvcs --help
```

## 常用命令

```bash
python -m zvcs add <path> [...]
python -m zvcs commit -m "message" --author-name "Name" --author-email "email@example.com"
python -m zvcs status
python -m zvcs log --limit 20
python -m zvcs diff                 # 工作区 vs 暂存区（暂存区覆盖 HEAD）
python -m zvcs diff --staged        # 暂存区 vs HEAD
python -m zvcs branch               # 列出分支
python -m zvcs branch feature-x     # 创建分支
python -m zvcs checkout feature-x   # 切换分支
python -m zvcs checkout <commit>    # 切换到提交（detached HEAD）
python -m zvcs checkout --force <target>  # 丢弃本地未保存改动后切换
python -m zvcs tag v0.1             # 给当前 HEAD 打标签
python -m zvcs verify               # 校验对象完整性
```

## 存储原理与技术细节

### 1. 目录结构

仓库初始化后会生成 `.zvcs/`：

- `.zvcs/repo.db`：SQLite 元数据（提交、清单、引用、blob 索引）
- `.zvcs/objects/packs/*.zip`：内容对象包（blob 实际字节）
- `.zvcs/index.json`：暂存区（下一次提交的快照草稿）
- `.zvcs/HEAD`：当前指向（分支引用或 detached commit）
- `.zvcs/config.toml`：本地配置（简易）
- `.zvcsignore`：忽略规则（支持 gitignore 常用子集）

### 2. 纯文本与二进制：都是“全量存储”

`zvcs` 对**纯文本文件**和**二进制文件**采用同一套存储方式：

- **全量存储，不做差异存储（delta）**。
- 每个文件版本都按“完整文件内容”保存为一个 blob 对象。
- 文本文件不会按行存 diff 补丁；二进制文件也不会按块存增量。
- `diff` 命令看到的文本行级差异是**查看时临时计算**出来的，不是磁盘上的存储格式。

这意味着：当一个文件（无论是 `.py` 纯文本，还是 `.png/.exe/.zip` 二进制）发生变化后，通常会产生新的内容哈希，从而保存一份**新版本的完整内容**。

### 3. 内容寻址与去重（blob）

- `add` 时按文件字节做 SHA-256（流式分块计算，不需要把大文件一次性读入内存）。
- 得到 `blob_hash` 后先查数据库：如果该 hash 已存在，则复用，不重复存储（内容去重）。
- 新 blob 会被写入 `.zvcs/objects/packs/pack-*.zip`：
  - Zip 条目名形如：`objects/<hash前2位>/<hash剩余部分>`
  - 使用 `ZIP_DEFLATED` 压缩（这是对单个对象的压缩，不是版本间差分）
  - 写入采用流式拷贝（适合较大的二进制文件）
- SQLite 的 `blobs` 表记录：`blob_hash / size / pack_name / entry_name / compression / created_at`。

### 4. 清单（manifest）与提交（commit）

- **Manifest（快照清单）**：记录某次快照包含的文件列表。
  - 每条记录包含：`path / blob_hash / mode / size / mtime_ns`
  - `manifest_id` 由清单条目的规范化 JSON（按 path 排序、固定序列化）做 SHA-256 得到
- **Commit（提交）**：记录一次版本快照。
  - 字段包括：`id / parent_id / manifest_id / author / message / created_at`
  - `commit_id` 由提交内容的规范化 JSON 做 SHA-256 得到
  - 历史是单亲链（`parent_id`），当前为简单 MVP 模型（非 Git 完整对象模型）

### 5. 暂存区、状态与检出

- `index.json` 保存暂存区条目（路径到 blob/mode/size/mtime 等）。
- `status` 对比三者：
  - `HEAD` 清单（已提交）
  - `index`（已暂存）
  - 工作区文件（当前磁盘内容）
  - 优先用 `mtime_ns/size` 快速判断，必要时回退到内容哈希。
- `checkout` 会把目标提交的清单恢复到工作区：
  - 从 zip 包中流式解出目标 blob（原子写入）
  - 写入后校验 hash/size
  - 默认拒绝覆盖有未保存改动的工作区（可用 `--force`）

### 6. Diff 与二进制文件

- 文本文件：输出 unified diff（便于查看代码改动）。
- 二进制文件：不做文本行 diff（避免乱码和大内存占用）；会显示 `Binary files differ`，并给出两侧的 hash/size。
- 二进制识别采用简单策略（读取前缀字节判断是否包含 `\x00`）。

### 7. 完整性校验（verify）

`zvcs verify` 会检查：

- 每个 blob 记录对应的 zip 条目是否存在
- blob 内容的实际 hash/size 是否与数据库记录一致（流式校验）
- manifest 引用的 blob 是否都有对应记录

### 8. 手动查看 Zip 中的全量备份（高级/排查用途）

由于对象是**全量存储**在 `.zvcs/objects/packs/*.zip` 中，你可以手动解压这些 zip 查看 blob 的原始内容（确实是对应文件版本的完整字节）。

但需要注意：

- zip 内部不是按“提交号/原始文件名”组织的目录，而是按内容哈希命名的对象（如 `objects/ab/...`）。
- 要确定“某次提交里的某个文件对应哪个 blob”，需要结合 `.zvcs/repo.db`（`commits -> manifest_entries -> blobs`）查询，或直接使用 `zvcs log` / `zvcs checkout` 恢复。
- 如果多个版本内容完全相同，会复用同一个 blob（去重）。

## 适合什么场景

- 想要一个简单、可本地运行、数据结构透明的版本快照工具
- 想把代码和少量/中量二进制资源一起做版本管理
- 想绕开 Git LFS 依赖，在 Gitee 免费账户场景下保留二进制文件的版本记录（以 `zvcs` 的对象包形式）

## 说明与限制（MVP）

- 这是一个 MVP，目标是简单可用、可移植、易理解，**不追求与 Git 完全兼容**。
- 历史模型为单亲提交链（当前不包含 merge 等复杂能力）。
- 忽略规则支持 `.zvcsignore` 的常用子集（非完整 gitignore 规范）。
- 二进制文件采用全量快照存储：版本多、文件大时，`.zvcs/objects/packs` 会增长（但相同内容会去重，且 zip 对单对象有 deflate 压缩）。
- “可在 Gitee 免费账户变相替代 Git LFS”指的是**不依赖 Gitee/Git LFS 服务**来保存二进制版本；若你把 `.zvcs` 随项目推送到远端平台，仍需遵守该平台对普通文件/仓库大小的限制。
