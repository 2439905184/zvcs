# zvcs

一个基于 **Zip + SQLite** 的轻量本地代码版本管理工具（Python MVP）。

## 特性（v0.1）
- 本地仓库初始化：`init`
- 暂存文件：`add`
- 提交快照：`commit`
- 查看状态：`status`
- 查看历史：`log`
- 切换版本/分支：`checkout`
- 分支与标签：`branch`, `tag`
- 差异查看：`diff`
- 仓库校验：`verify`

## 存储模型
- `.zvcs/repo.db`：SQLite 元数据（提交、清单、引用、对象索引）
- `.zvcs/objects/packs/*.zip`：按内容哈希去重的 blob 对象包
- `.zvcs/index.json`：暂存区
- `.zvcs/HEAD`：当前分支/提交

## 快速开始
```bash
# 在当前项目目录
python -m zvcs init
python -m zvcs add .
python -m zvcs commit -m "init" --author "You <you@example.com>"
python -m zvcs status
python -m zvcs log
```
## 也可安装后使用
```bash
pip install -e .
zvcs --help
```
## 常用命令
```bash
python -m zvcs add <path> [...]
python -m zvcs commit -m "message" --author "Name <email>"
python -m zvcs status
python -m zvcs log --limit 20
python -m zvcs diff                 # 工作区 vs 暂存区
python -m zvcs diff --staged        # 暂存区 vs HEAD
python -m zvcs branch               # 列出分支
python -m zvcs branch feature-x     # 创建分支
python -m zvcs checkout feature-x   # 切换分支
python -m zvcs checkout <commit>    # 切换到提交（detached）
python -m zvcs tag v0.1             # 给当前 HEAD 打标签
python -m zvcs verify               # 校验对象完整性
```

## 说明
- 这是一个 MVP，目标是简单可用、可移植、易理解，不追求与 Git 完全兼容。
- 忽略规则支持简单的 `.zvcsignore`（类似 gitignore 的常用子集）。
- 默认不会覆盖有未保存改动的工作区（`checkout` 会拒绝）。
