# ESP32-Agent 协作约定

用户要求为本项目保留真实、连续的 Git 历史，并将每次完成的项目更新和文档一起同步到 Leoxsir/ESP32-Agent。用户当次明确要求只读、暂不提交或暂不推送时，依其要求处理。

1. 开始前核对分支、origin 和已有改动。保留未完成工作与用户暂存区。只在 main 同步到指定仓库，不改写历史、不强推、不自动合并冲突。
2. 完成一项实际改动后，依据 diff 更新 README.md 的对应章节和近期更新。记录实际行为、复现命令、测试结果和仍未验证的边界。较长说明放到 docs/ 并从首页链接。不要为了增加提交次数拆分、倒填时间或重复生成无变化记录。
3. 在临时副本中运行 python3 -B -m unittest discover -s tests，并按变更补充相关验证。检查文档相对链接及 git diff --check。不要对真实设备、模型或 EDA 工程执行未经指定的操作。
4. 逐项核对拟提交文件。排除密钥、本机模型与串口设置、私有地址、会话、数据库、上传的资料、构建产物和临时日志。不要用 git add . 或强制加入忽略项。
5. 对已验证且属于本次工作的改动按实际内容提交，按下方流程通过 GitHub 连接器同步。若远端领先、工作区混有无关改动、验证失败或无法认证，保留现场并报告原因。

## 本机与 GitHub 对应关系

当前 Mac 的 Git 和 GitHub 连接器分别生成提交对象。两边 SHA 不同，以完整文件树 SHA 一致为准。无需在仓库保存令牌。禁止直接向独立历史强推。

1. 用 GitHub fetch_commit 读取 Leoxsir/ESP32-Agent 的 main。远端提交说明末尾的 Local-Commit 指向对应本地提交。先确认它是本地 HEAD 或其祖先，且远端 SHA 与本地 git config --local forge.remoteHead 相符。中断后若远端已前进，仅在确认是本次同步且文件树一致后修复指针。其他差异停止并报告。
2. 远端对应 HEAD 且没有待处理变更时退出。否则按先后顺序同步尚未上传的本地提交。用 git ls-tree -r 列出该提交的完整树。沿用基线已有的 blob SHA，新增或修改的 blob 用 git cat-file blob 读取原始字节，经 base64 交给 GitHub create_blob。比对每个返回的 SHA。不要将文件内容打印到会话。
3. 用完整的 path、mode、type、sha 列表调用 create_tree，不设 base_tree_sha。确认返回值等于 git rev-parse 提交号^{tree}。以刚读取的远端 HEAD 为 parent，用 create_commit 保留本地说明并另起一行追加 Local-Commit: 本地完整提交号。
4. 用 update_ref 更新 main，expected_sha 必须等于之前读取的远端 SHA，force=false。回读 main 验证 SHA 后再写入 git config --local forge.remoteHead 新远端SHA。失败时保留待同步提交，下次重试，不重复创建本地提交。
