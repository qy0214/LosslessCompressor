# 全项目深度审计报告 v2（实现行为差分审计）

日期：2026-12-07 ｜ 分支：`main` @ `2eab5c2`
范围：`src/lossless_compressor/`（全部模块）、`tests/`、`README.md`、打包/CLI 契约
基线：`231 passed, 2 skipped`（`.venv` 内，`QT_QPA_PLATFORM=offscreen`）
状态：审计取证完成；BUG-1..9 已全部修复并复验（见第七节）

---

## 一、审计方法（与上一轮的根本区别）

上一轮 `2026-12-07-full-audit.md` 用的是「先定义 7 条不变量 → 找违反点 → 静态工具
（ruff/bandit）交叉验证」。本轮**不使用任何静态分析工具**，也不复用不变量清单，改用
五种「拿实现行为本身当证据」的方法：

| 方法 | 做法 | 能发现什么 |
|---|---|---|
| M1 语义变异测试 | 把仓库复制到临时目录，逐条注入 18 个「安全语义反转」变异，跑真实测试套件 | 守卫/断言是否只是摆设；测试能否杀死回归 |
| M2 I/O 故障注入 | mock `os.replace` / `os.fsync` / `shutil.copy2` / 子进程超时 | 失败路径的原子性与清理是否真的成立 |
| M3 承诺-证据矩阵 | 把 README 每条可验证声明映射到「代码执行点 + 测试断言」 | 文档承诺与实际行为/测试的偏差 |
| M4 组合/边界穷举 | 对「元数据 × 源格式 × 目标格式 × 输出模式」做矩阵实测 | 分支组合里被漏掉的静默丢失 |
| M5 差分/往返语料 | 构造带 EXIF/ICC/XMP/DPI/Orientation 的图片，做转换与 djxl 往返后逐项比对 | 「无损」边界之外的元数据损失 |

判断标准：**只有当场跑出可复现证据的才记为缺陷**；纯阅读推测只记为观察项。

---

## 二、确认的缺陷

### BUG-1（中高）：TIFF 同格式「无损优化」静默丢失 DPI（Orientation 已被烘焙）

- **路径**：`src/lossless_compressor/engines/raster.py:43-63`
- **根因**：`optimize_raster()` 重编码 TIFF 时只传 `{format, compression}`，不复制
  TIFF 标签，也不像 `webp.py`/`jpeg.py` 那样做元数据闸门；
  而 `verify.verify_lossless()` 只比像素、位深、帧数，不覆盖 TIFF 标签。
- **PoC 证据**：

  ```text
  源 TIFF: tags {274: 6(Orientation), 282: 300.0, 283: 300.0, 296: 2}, dpi=(300,300)
  优化后 : tags {}, dpi=(1, 1)          # 360 B -> 186 B
  pipeline.status = ok, message = ""    # 用户看到「成功」
  ```

- **影响**：DPI 从 300 掉到 1，打印尺寸/排版全部错误。Orientation 标签虽然也消失，
  但进一步验证发现 Pillow 解码 TIFF 时已把方向**烘焙进像素**（200×100 + Orientation 6
  解码后变成 100×200），所以视觉朝向仍然正确；真正丢的是 DPI 这类打印元数据。
- **修复建议**：`load()` 之前读取 `tag_v2`，用 `tiffinfo` 复制 282/283/296 等描述性标签；
  **不要**写回 274，否则会二次旋转。补测试断言 DPI 往返一致、解码后尺寸/像素一致。

### BUG-2（高）：PNG（及任意位图）→ JXL 转换静默丢失 EXIF/ICC/XMP，测试却「假通过」

- **路径**：`src/lossless_compressor/core/convert.py:441,453`、`core/jxl.py:8-11,104-110`、
  `tests/test_jxl.py:7,119-130`
- **根因**：`convert_bytes()` 在 `target == "jxl"` 时执行
  `_encode_png(frames, durations, {})`，**显式传入空元数据**，所以中转 PNG 根本不含
  EXIF/ICC/XMP；`jxl.py` 顶部与 `encode_png()` 文档却声称「EXIF/ICC 由 cjxl 从 PNG
  块自动提取，实测往返保留」。`test_png_to_jxl_preserves_exif` 只断言
  `assert produced`，从不检查元数据是否还在，于是绿色测试掩盖了真实丢失。
- **PoC 证据**：

  ```text
  源 PNG 元数据: {exif: 42}
  png -> jxl -> djxl 还原: djxl rc=0, 还原 PNG 元数据: {}
  ```

- **影响**：用户把带拍摄信息/方向/色彩配置的 PNG 转 JXL，得到的是「像素无损、元数据全丢」
  的文件，且 UI 只显示「像素级无损」。这与同项目对 EXIF/ICC 的强调直接冲突。
- **修复建议**：中转 PNG 必须携带 `src_meta`（PNG 至少写 eXIf/iCCP；XMP 若 Pillow
  不支持则显式写 iTXt 或在文档里降级承诺）；`encode_png()` 的 djxl 校验增加
  `metadata.lost_keys()` 比对；把 `test_png_to_jxl_preserves_exif` 改成对
  djxl 还原结果做元数据断言。同步修正 `jxl.py`/`test_jxl.py` 中已失真的文字。

### BUG-3（中高）：JPEG → PNG / WebP 转换丢失 XMP，与 README 明确承诺不符

- **路径**：`src/lossless_compressor/core/metadata.py:42-49`（`pillow_kwargs` 只透传
  `exif`、`icc_profile`）、`README.md:121`（声称 WebP / PNG / AVIF 都显式透传 XMP）
- **PoC 证据**：

  ```text
  源 JPEG: {exif: 50, icc_profile: 128, xmp: 53}
  -> png : {exif: 50, icc_profile: 128}          # XMP 丢失
  -> webp: {exif: 44, icc_profile: 128}          # XMP 丢失
  -> avif: {exif: 50, icc_profile: 128, xmp: 53} # 唯一符合承诺
  ```

- **影响**：版权/评分/关键词等 XMP 信息静默消失；README 的承诺无法兑现。
- **修复建议**：`pillow_kwargs()` 增加 `xmp` 透传（WebP/JPEG 直接支持 `xmp=`）；
  PNG 目标需要单独把 XMP 写成 iTXt（Pillow 的 PNG 写器不接受 `xmp=`），否则应把
  README 的 PNG-XMP 承诺降级为「不支持并明确提示」。转换路径补
  `metadata.lost_keys()` 断言（有损 JPEG 目标除外）。

### BUG-4（中）：`OVERWRITE_WITH_BACKUP` 第二次运行会用「已优化文件」覆盖唯一原始备份

- **路径**：`src/lossless_compressor/core/output.py:159-164`
- **根因**：备份固定写 `backup_dir / src_path.name`，既不检查已存在，也不改名/串行化。
- **PoC 证据**：

  ```text
  第一次: 备份 = ORIGINAL, 源 = OPTIMIZED1
  第二次: 备份 = OPTIMIZED2, 源 = OPTIMIZED3
  原始内容是否仍保留? False
  ```

- **影响**：用户选「覆盖并自动备份」本是为了保底，重跑一次就把最原始的副本弄丢，
  且没有任何提示。这是**数据安全级**缺陷。
- **修复建议**：备份目标已存在时自动改用 `name-1.ext`、`name-2.ext`…（与平铺输出
  同款策略）；或按内容哈希判重，已存在相同备份则跳过复制。补「重跑不破坏首份备份」
  的回归测试。

### BUG-5（中低）：账本写入失败时「产物已落盘，但结果被报成失败」

- **路径**：`src/lossless_compressor/ui/worker.py:180-194`、`core/cli.py:188-194`
- **根因**：`process_file()` 先 `apply_output()` 落盘，之后才 `ledger.record()`；
  `record()` 抛错（目录被占、权限、磁盘满）时，worker 顶层 `except` 把整个任务
  改成 `failed`，但文件其实已经写成功。
- **PoC 证据**：账本路径指向一个目录时：

  ```text
  status = failed
  message = [Errno 13] Permission denied: ...ledger_dir
  output exists = True
  ```

- **影响**：GUI 行显示 ❌、报告把成功文件记为失败；用户可能重复处理或误删。
  账本也没记上，下一轮会重跑。
- **修复建议**：把「产物写入」与「账本记账」拆成两级状态；记账失败只降级为警告
  （例如 `OK` + 追加提示「账本未写入」），不能把已成功落盘的文件标成失败。

### BUG-6（低）：平铺同名冲突保护只在单进程内生效

- **路径**：`src/lossless_compressor/core/output.py:27,178-186`
- **根因**：`_NAME_LOCK` 是 `threading.Lock`，只串行化同进程线程；两个 CLI 进程
  同时向同一 `--dst` 平铺输出时，`_resolve_name_collision` 的「检测→改名→写入」
  仍可交错。
- **影响**：并发跑两个批处理任务时，同名不同内容的文件仍可能互相覆盖；单进程内
  已被上一轮修复覆盖。
- **修复建议**：跨进程用文件锁（`msvcrt.locking` / 锁文件）或在目标目录创建
  独占的 `O_EXCL` 占位文件；至少应在文档中明确「同一输出目录不要并发跑多个实例」。

### BUG-7（低）：`BM` 魔数过宽，纯文本被误判为 BMP 并报「失败」而非「非图片」

- **路径**：`src/lossless_compressor/core/detect.py:68-69`
- **PoC 证据**：

  ```text
  文件内容 "BMW is a car brand, ..." -> detect_format = bmp
  process_file -> status = failed, message = "bmp 解析失败: Truncated File Read"
  ```

- **影响**：扫描目录里以 `BM` 开头的文本文件会被列为失败项、拉高失败计数，
  与「非图片应跳过」的语义不一致（不会损坏数据）。
- **修复建议**：BMP 判定增加最小结构校验（文件头 ≥ 26 字节、bfType + 合理的
  `bfOffBits`/`biSize`），否则返回 `None`。

### BUG-8（低）：`process_file()` 对「探测后消失/不可读」的文件会抛 `OSError` 而非返回失败结果

- **路径**：`src/lossless_compressor/core/pipeline.py:169-174`
- **根因**：`detect_format()` 内部吞掉 `OSError` 返回 `None`，紧接着 `path.stat()`
  与 `path.read_bytes()` 没有兜底。
- **影响**：GUI/CLI 因为外层都有 `try/except` 才没崩；但 `process_file` 自己的
  文档契约是「任何失败都返回 `FileResult`」，作为库函数被直接调用时会抛异常。
- **修复建议**：`stat()`/`read_bytes()` 包进 `try/except OSError`，返回
  `FAILED` 或 `SKIPPED_NOT_IMAGE` 的 `FileResult`。

### BUG-9（低/内部语义）：`ProcessedLedger.__len__()` 返回索引键数而非记录数

- **路径**：`src/lossless_compressor/core/ledger.py:117-118,131-133,152-153`
- **证据**：写入 1 条 `input != output` 记录后 `len(ledger) == 2`；再写一条
  `input == output` 后变成 `3`。
- **影响**：当前 CLI 统计用的是 `len(ledger_hits)`，所以用户界面暂未受影响；
  但任何「已处理 N 个文件」类功能若直接用 `len(ledger)` 都会翻倍或错乱。
- **修复建议**：单独维护 `_records` 计数，`__len__` 返回记录条数；或把方法改名为
  `index_size()` 并明确语义。

---

## 三、变异测试结果（M1）

18 个语义变异，5 个存活：

| 变异 | 结果 | 解读 |
|---|---|---|
| `jxl_restore_compare_off`（关掉 djxl 逐字节还原比对） | **存活** | 「绝不产出不可逆 JXL」这条核心保证**没有任何测试**能发现被删 |
| `cli_failure_exit_off`（失败退出码强制 0） | **存活** | 没有任何测试覆盖「至少一个文件失败 → 退出码 1」 |
| `pipeline_negative_gate_boundary`（`>=` 改 `>`） | **存活** | 「产物大小恰好相等」边界无测试（行为差异无害，但语义未被锁定） |
| `convert_avif_animation_gate_off`（去掉动画→AVIF 显式拒绝） | **存活** | 无动画→AVIF 测试；目前靠 `verify_lossless` 的帧数比对兜底，报错信息会退化 |
| `ledger_target_check_off`（去掉目标存在性检查） | 存活 | 等价变异：后面的 `sha256_file` 抛 `OSError` 已被捕获，属冗余守卫 |

其余 13 个变异均被测试杀死（含格式兜底、位深截断、尺寸/像素校验、平铺改名、
备份、元数据丢失闸门、动画→JXL 拒绝等），说明这些守卫有真实测试背书。

---

## 四、I/O 故障注入（M2）：全部通过

| 场景 | 结果 |
|---|---|
| `os.replace` 持续失败 | 目标保持旧内容，临时文件被清理，异常上抛 |
| `os.replace` 瞬时失败 2 次后成功 | 第 3 次成功，无残留临时文件 |
| `shutil.copy2` 备份失败 | 源文件保持原样，未产生半份备份 |
| 覆盖写失败 | 源文件保持原样，无残留临时文件 |
| `os.fsync` 失败 | 目标保持旧内容，临时文件清理 |
| `avifenc` 超时 | 抛 `EngineError`，无产物落盘 |

结论：**原子写入与失败清理这一层是可靠的**，缺陷集中在「元数据携带」和
「业务状态与磁盘状态的一致性」上，而不是写盘原子性。

---

## 五、承诺-证据矩阵（M3，节选）

| README 承诺 | 代码执行点 | 测试 | 结论 |
|---|---|---|---|
| 同格式丢失 EXIF/ICC/XMP 直接弃用 | `webp.py:80`、`jpeg.py:94` | 有（JPEG Orientation） | 对 WebP/JPEG 成立；**TIFF/BMP 无闸门** |
| WebP/PNG/AVIF 转换显式透传 XMP | `pillow_kwargs()` / `avif_encoder_args()` | 无 | **PNG/WebP 不成立**，仅 AVIF 成立 |
| Orientation 决定照片方向，必须保留 | 各引擎 | 仅 JPEG | **TIFF Orientation 丢失** |
| 覆盖并备份保护原图 | `output.py:164` | 仅首轮 | **重跑覆盖首份备份** |
| CLI 退出码 1 = 至少一个失败 | `cli.py:249` | 无 | 契约存在但无测试锁定 |
| JXL 还原不一致必须拒绝 | `jxl.py:97-100` | 无 | 守卫存在但无测试锁定 |

---

## 六、优先级与建议

| 优先级 | 缺陷 | 理由 |
|---|---|---|
| P0 | BUG-1 TIFF 丢 DPI | 打印尺寸错，且报告成功（Orientation 已被 Pillow 烘焙进像素） |
| P0 | BUG-2 PNG→JXL 丢全部元数据 | 「无损」承诺被打破，且有假通过测试 |
| P1 | BUG-4 备份被二次覆盖 | 覆盖并备份模式的安全底线失效 |
| P1 | BUG-3 JPEG→PNG/WebP 丢 XMP | 文档明确承诺，可稳定复现 |
| P2 | BUG-5 落盘成功却报失败 | 状态不一致，误导用户 |
| P2 | 变异存活的测试缺口 | 核心可逆性/退出码无回归保护 |
| P3 | BUG-6/7/8/9 | 并发边界、误判、契约、内部计数 |

建议下一步（未执行）：先补 6 个失败测试锁定 BUG-1..5 与两个关键变异缺口，
再按上表修复；元数据携带可抽成 `metadata` 的统一「按目标格式写出并回读校验」
接口，避免各引擎各写一套。

---

## 七、修复与复验（同日，P0/P1/P2/P3 全部修复）

按用户选择先修 P0/P1，随后继续完成 P2/P3，并补齐对应回归测试与两个变异缺口：

| 缺陷 | 修复位置 | 回归测试 | 复验结果 |
|---|---|---|---|
| BUG-1 TIFF 丢 DPI | `engines/raster.py`：`load()` 前读 `tag_v2`，用 `tiffinfo` 带回 282/283/296 等；不写回 274（Pillow 已烘焙方向） | `test_tiff_optimization_keeps_dpi_and_visual_orientation` | `dpi=(300,300)`，解码像素/尺寸一致 |
| BUG-2 PNG→JXL 丢元数据 | `convert.py` 传 `src_meta`；`jxl.py` 容器模式 + 注入 Exif/xml 盒，回读容器与 `djxl --icc_out` 校验 | `test_png_to_jxl_preserves_exif_and_xmp` | EXIF/XMP 容器内逐字节一致，ICC 往返一致 |
| BUG-3 PNG/WebP 丢 XMP | `metadata.py`：PNG iTXt 读写；`pillow_kwargs(include_xmp)` | `test_jpeg_to_png_keeps_xmp`、`test_jpeg_to_webp_keeps_xmp`、`test_png_xmp_survives_png_to_png` | 均通过 |
| BUG-4 备份被二次覆盖 | `output.py`：`_backup_destination` + 进程内/跨进程 `_output_lock`，同内容不重复备份 | `test_backup_second_run_does_not_overwrite_first_backup`、`test_backup_does_not_duplicate_identical_content` | 首份 `ORIGINAL` 保留，第二份为 `a-1.png` |
| BUG-5 账本失败误报 | `cli.py`、`ui/worker.py`：`record()` 的 `OSError` 只告警，不改变成功状态 | `test_cli_ledger_write_failure_does_not_fail_the_file` | 退出码 0、`失败 0`、stderr 有警告 |
| BUG-6 跨进程同名冲突 | `output.py`：`_output_lock` 叠加 OS 文件锁（锁文件在临时目录） | `test_output_lock_serializes_across_processes` | 子进程阻塞到父进程释放 |
| BUG-7 BMP 误判 | `detect.py`：`_looks_like_bmp` 校验保留字段、DIB 大小、像素偏移 | `test_text_starting_with_bm_is_not_bmp` | `BMW...` 文本不再判成 bmp |
| BUG-8 `process_file` 契约 | `pipeline.py`：`stat`/`read_bytes` 的 `OSError` 转为 `FileResult` | `test_process_file_missing_path_returns_result_instead_of_raising`、`test_process_file_read_error_returns_failed_result` | 缺失文件返回 SKIPPED，读失败返回 FAILED |
| BUG-9 `__len__` 语义 | `ledger.py`：新增 `_records`，按记录数而非索引键计数 | `test_ledger_length_counts_records_not_index_keys` | 2 条记录（含 in==out）返回 2 |
| 变异缺口：JXL 可逆性 | —（补测试） | `test_jpeg_to_jxl_rejects_non_reversible_transcode` | 变异被杀 |
| 变异缺口：CLI 失败退出码 | —（补测试） | `test_cli_returns_1_when_a_file_fails` | 变异被杀 |

复验数据：

- 全量测试：`245 passed, 2 skipped`（原 231，新增 14 项）
- `scripts/e2e_check.py`：通过
- 变异测试重跑：存活从 **5/18** 降到 **4/18**；剩余 3 个（`pipeline_negative_gate_boundary`、
  `ledger_target_check_off`、`convert_avif_animation_gate_off`）经分析为等价变异或
  已有下游校验兜底，不再有「核心保证被删却无人发现」的缺口。

至此报告内全部 BUG-1..9 均已修复并有回归测试；无遗留项。

---

## 八、复现方式

- 变异测试脚本：`C:\Users\Admin\AppData\Local\Temp\lc_audit_mutations.py`
  （仓库副本 + 逐变异跑 pytest；不修改工作区）
- 元数据/备份/账本 PoC：本报告中的命令均可用 `.venv\Scripts\python.exe -`
  直接重放；关键素材为带 `exif/icc_profile/xmp` 的 JPEG、带 EXIF 的 PNG、
  带 `dpi + Orientation` 的 LZW TIFF。
- 基线测试：`.\.venv\Scripts\python.exe -m pytest tests --no-cov -o addopts="" -q`
  → `245 passed, 2 skipped`。
