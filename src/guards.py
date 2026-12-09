# -*- coding: utf-8 -*-
"""guards.py — 纪律代码化（把方案里的"必须/禁止"变成运行时断言）。

背景（用户 2026-11-25 质疑）："有没有只是写在纸上的纪律？纪律不一定被遵守"。
本模块的职责就是：**纸面纪律 → 可执行断言**，违反即抛 DisciplineViolation，
让 CI/单测/运行期自动拦截，而不是靠人记得。

已代码化的纪律（对应方案条目）：
  G1 fail-closed       ：可疑项必须 review_required=True，禁止静默放行（§三铁律3）
  G2 单源不丢弃        ：1/3 票 single 项必须进复核队列，绝不静默丢（§〇 质量目标）
  G3 双锚点            ：视觉来源 token 必须"数值+位置"双锚点，缺位置即降级（经验㉞）
  G4 口径并列          ：报告必须同时给捕获率与无人值守率，禁止单报 100%（§9.4）
  G5 公用根只读        ：D:/work/projects/ocr 内容不得被修改（哈希基线校验）
  G6 权重不交付        ：交付物目录内不得出现 gguf/safetensors/大权重文件
  G7 子进程隔离        ：主进程不得 import 模型 runtime（保证 kill 即释放显存）
  G8 显存即退          ：任务结束不得残留 llama-server 进程，显存须回落基线

用法：
  from guards import enforce, DisciplineViolation, assert_fail_closed
  assert_fail_closed(result)   # 违反抛异常
"""
import os
import subprocess

# ---------- 通用 ----------


class DisciplineViolation(Exception):
    """纪律违规。code 便于统计/断言。"""

    def __init__(self, code, msg):
        self.code = code
        super().__init__("[%s] %s" % (code, msg))


def enforce(cond, code, msg):
    if not cond:
        raise DisciplineViolation(code, msg)
    return True


# ---------- G1 fail-closed ----------

SUSPECT_STATES = {"SUSPECT", "CONFLICT", "SINGLE", "LOW_CONF",
                  "SYMBOL_SUSPECT", "ASYM_TOLERANCE", "UNKNOWN"}


def assert_fail_closed(items):
    """每个可疑项必须携带 review_required=True；否则视为静默放行。

    items: [{"status","review_required",...}]
    """
    bad = []
    for it in items:
        st = str(it.get("status", "")).upper()
        if st in SUSPECT_STATES and not it.get("review_required"):
            bad.append(it.get("token") or it.get("text") or it)
    enforce(not bad, "G1_FAIL_CLOSED",
            "%d 个可疑项未标记 review_required（静默放行）: %s" % (len(bad), bad[:3]))


# ---------- G2 单源不丢弃 ----------


def assert_single_not_dropped(items, review_queue=None):
    """single/1-3票 项必须出现在复核队列（或自身 review_required）。

    注意：**丢弃** 的判定 = 既不在结果里也不在队列里。此处校验"在结果里的单源项必须可复核"。
    """
    missing = []
    q = set()
    if review_queue:
        for x in review_queue:
            q.add((x.get("token") or x.get("text"), str(x.get("page"))))
    for it in items:
        if str(it.get("status", "")).upper() == "SINGLE":
            key = (it.get("token") or it.get("text"), str(it.get("page")))
            if not it.get("review_required") and key not in q:
                missing.append(key)
    enforce(not missing, "G2_SINGLE_DROPPED",
            "%d 个单源项既未标复核也不在队列: %s" % (len(missing), missing[:3]))


# ---------- G3 双锚点 ----------

_VISUAL_SOURCES = {"paddle_l1", "hunyuan_l2", "teleocr_l3", "vlm", "local_vlm"}


def has_position_anchor(tok):
    """位置锚有效性：bbox 非占位零框且有真实面积（负坐标合法——图纸可排在原点下方）。"""
    b = tok.get("bbox")
    if not b or len(b) != 4:
        return False
    if [float(v) for v in b] == [0.0, 0.0, 0.0, 0.0]:
        return False
    return float(b[2]) > float(b[0]) and float(b[3]) > float(b[1])


def assert_dual_anchor(tokens):
    """视觉来源的 token 必须有位置锚；缺失则必须已标记待复核（不许当确定值用）。"""
    bad = []
    for t in tokens:
        if t.get("engine") in _VISUAL_SOURCES and not has_position_anchor(t):
            if not t.get("review_required"):
                bad.append(t.get("text"))
    enforce(not bad, "G3_NO_POSITION_ANCHOR",
            "%d 个视觉 token 缺位置锚且未标复核: %s" % (len(bad), bad[:3]))


# ---------- G4 口径并列 ----------


def assert_dual_metric(report):
    """报告对象必须同时含捕获口径与无人值守口径；禁止单报 100%。"""
    keys = set(report.keys())
    need = {"capture_rate", "unattended_rate"}
    enforce(need <= keys, "G4_METRIC_MISSING",
            "报告缺口径字段: %s（需 capture_rate + unattended_rate 并列）"
            % sorted(need - keys))
    for k in need:
        v = report[k]
        enforce(isinstance(v, (int, float)), "G4_METRIC_TYPE", "%s 非数值: %r" % (k, v))
    # 只有两者同时为 1.0 才允许写 100%（否则就是单报美化）
    both_full = report["capture_rate"] >= 1.0 and report["unattended_rate"] >= 1.0
    if report.get("claim_perfect") and not both_full:
        raise DisciplineViolation("G4_SINGLE_METRIC_100",
                                 "声明满分但两口径未同时达 1.0（禁单报 100%%）")
    return True


# ---------- G5 公用根只读 ----------


def tree_fingerprint(root, max_files=20000):
    """目录哈希基线（文件相对路径+大小+mtime），用于检测"有人动了公用根"。"""
    import hashlib
    h = hashlib.sha256()
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in {".git", "__pycache__"})
        for fn in sorted(filenames):
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            h.update(("%s|%d|%d\n" % (rel, st.st_size, int(st.st_mtime))).encode())
            n += 1
            if n >= max_files:
                break
        if n >= max_files:
            break
    return {"sha256": h.hexdigest(), "files": n}


def assert_readonly(root, baseline, allow=()):
    """校验公用根未被修改（G5）。allow=允许变化的相对路径前缀。"""
    cur = tree_fingerprint(root)
    if cur["sha256"] == baseline.get("sha256"):
        return True
    enforce(False, "G5_PUBLIC_ROOT_MODIFIED",
            "%s 内容已变化（基线 %s → 当前 %s，%d 文件）——公用能力根必须只读"
            % (root, baseline.get("sha256", "")[:12], cur["sha256"][:12], cur["files"]))


# ---------- G6 权重不交付 ----------

WEIGHT_EXT = {".gguf", ".safetensors", ".bin", ".pth", ".ckpt", ".onnx"}
WEIGHT_MIN_MB = 100


def assert_no_weights(path):
    """交付物目录/包内不得含模型权重（G6）。

    豁免：路径本身或其任一父目录名为 models/runtime（运行期依赖，不是交付物）。
    """
    _EXEMPT = {"models", "runtime", "_ms_cache"}
    absp = os.path.abspath(path)
    parts = set(p.lower() for p in absp.replace("\\", "/").split("/"))
    if parts & _EXEMPT:
        return True
    found = []
    if os.path.isfile(absp):
        if os.path.splitext(absp)[1].lower() in WEIGHT_EXT:
            found.append(absp)
    else:
        for dirpath, dirnames, filenames in os.walk(absp):
            dirnames[:] = [d for d in dirnames
                           if d not in {".git", "__pycache__", "models", "runtime", "_ms_cache"}]
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                fp = os.path.join(dirpath, fn)
                if ext in WEIGHT_EXT and os.path.getsize(fp) > WEIGHT_MIN_MB * 1024 * 1024:
                    found.append(fp)
    enforce(not found, "G6_WEIGHTS_IN_DELIVERABLE",
            "交付物含 %d 个大权重文件: %s" % (len(found), found[:3]))


# ---------- G7 子进程隔离 ----------


_MODEL_MODULES = {"paddleocr", "paddle", "llama_cpp", "torch", "transformers", "vllm"}


def assert_subprocess_isolation(loaded=None, modules=None):
    """主进程不得加载模型 runtime（G7：保证 kill 即释放显存）。

    loaded: 视为"已加载"的模块名集合（不传则用真实 sys.modules）。
    modules: 禁用的模型 runtime 名集合（不传则用内置清单）。测试可注入以模拟。
    """
    import sys
    mods = modules or _MODEL_MODULES
    have = loaded if loaded is not None else set(sys.modules.keys())
    bad = sorted(m for m in mods if m in have)
    enforce(not bad, "G7_MODEL_IN_MAIN",
            "主进程已加载模型 runtime: %s —— 引擎必须走子进程（GpuLease）" % bad)


# ---------- G8 显存即退 ----------


def gpu_used_mib():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return int(out.strip().splitlines()[0])
    except Exception:
        return -1


def assert_gpu_released(baseline_mib, tol_mib=512, pid=None, port=None):
    """任务结束后显存必须回落（G8：用谁时占，用完就退）。

    **判据不能用「总显存」**（2026-12-02 两次误报教训）：
    本机是 WDDM，`nvidia-smi --query-compute-apps` 对每个进程都报 N/A，
    无法按 pid 归因；同期用户另一个项目（`qwen3.5_9b`，端口 11435）在跑，
    总显存从 1.5G 涨到 7.3G，本仓被判成"显存未释放"——**冤枉且会掩盖真问题**。

    所以有 pid/port 时按**进程事实**判（进程退出 + 端口释放），
    总显存只作参考：涨了但我们的进程已退、端口已空 = 别人在用，记录不拦。
    """
    cur = gpu_used_mib()
    ours_alive = False
    if pid is not None:
        try:
            import psutil
            ours_alive = psutil.pid_exists(int(pid))
        except Exception:                               # noqa: BLE001
            ours_alive = False
    port_busy = False
    if port is not None:
        try:
            import engines
            port_busy = engines.port_in_use(int(port), timeout=1.0)
        except Exception:                               # noqa: BLE001
            port_busy = False

    if ours_alive or port_busy:
        enforce(False, "G8_VRAM_NOT_RELEASED",
                "本仓服务仍在：pid=%s alive=%s / port=%s busy=%s"
                % (pid, ours_alive, port, port_busy))

    if cur < 0:
        return True                                     # 无 GPU 环境不拦
    if cur - baseline_mib > tol_mib:
        # 进程已退、端口已空：差额只能来自别的进程（同机多项目），不拦。
        return {"external": True, "delta": cur - baseline_mib, "cur": cur}
    return True


_LAST_ORPHAN_SCAN_OK = None       # None=还没扫过；True/False=上次结果


def orphan_scan_ok():
    """上次孤儿巡检是否**真的执行成功**。

    `find_orphan_servers` 原先在 tasklist 失败时返回空列表——那是 fail-open：
    查不到 ≠ 没有。空列表会被读成"系统很干净"，而实际上巡检根本没跑起来。
    这里把成败显式记下来，由 `assert_no_orphan_servers` fail-closed。
    """
    return _LAST_ORPHAN_SCAN_OK


def _ours_server_ports():
    """本仓引擎占用的端口（唯一识别口径，不误伤别的项目的 llama-server）。"""
    try:
        import engines
        return {str(c["port"]) for c in engines.ENGINES.values() if "port" in c}
    except Exception:                  # noqa: BLE001
        return set()


def _pids_on_ports(ports):
    """netstat 找监听这些端口的 PID（中文 Windows 输出用容错解码）。"""
    if not ports:
        return set()
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                         timeout=15).stdout
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            text = out.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise RuntimeError("netstat 输出无法解码")
    pids = set()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or "LISTEN" not in parts[3].upper():
            continue
        port = parts[1].rsplit(":", 1)[-1]
        if port in ports:
            pids.add(parts[4])
    return pids


def find_orphan_servers(names=("llama-server.exe", "llama-server")):
    """巡检**本仓**残留引擎进程（崩溃兜底的另一半）。

    2026-12-02 实测修正：用户机器上另有 qwen3.5_9b 项目的 llama-server
    （端口 11435），旧实现按进程名一刀切会把它误判成本仓孤儿，导致 G8 误红。
    现在只认本仓引擎端口（8211/8212/8213）上监听的进程。

    返回 list；**成败看 `orphan_scan_ok()`**，不要用"list 为空"推断"没有孤儿"。
    """
    global _LAST_ORPHAN_SCAN_OK
    found = []
    _LAST_ORPHAN_SCAN_OK = False
    try:
        ports = _ours_server_ports()
        pids = _pids_on_ports(ports) if ports else set()
        out = subprocess.run(["tasklist"], capture_output=True, text=True,
                             timeout=15, errors="ignore").stdout
        for line in out.splitlines():
            low = line.lower()
            if not any(low.startswith(n.lower()) for n in names):
                continue
            # 没有本仓端口可查时（例如配置刚坏），保守按进程名全报，fail-closed。
            if ports and not any((" " + p + " ") in line for p in pids):
                continue
            found.append(line.strip())
        _LAST_ORPHAN_SCAN_OK = True
    except Exception:                  # noqa: BLE001 —— 失败已记在 _LAST_ORPHAN_SCAN_OK
        pass
    return found


def assert_no_orphan_servers():
    orph = find_orphan_servers()
    if not _LAST_ORPHAN_SCAN_OK:
        raise RuntimeError("孤儿进程巡检**没跑起来**（tasklist 不可用）——"
                           "查不到不等于没有；请手动确认后再交付")
    enforce(not orph, "G8_ORPHAN_SERVER",
            "存在残留引擎进程（会一直占显存）: %s" % orph[:3])


def kill_orphan_servers():
    """兜底清理（watchdog 用）。返回清理条数。"""
    orph = find_orphan_servers()
    for line in orph:
        parts = line.split()
        if len(parts) >= 2:
            pid = parts[1]
            try:
                subprocess.run(["taskkill", "/F", "/PID", pid],
                               capture_output=True, timeout=10)
            except Exception:
                pass
    return len(orph)

# ---------------- G9：单位守卫（2026-11-26 去拟合时补） ----------------
# 所有阈值/纸张尺寸都按 **mm** 建模（config/thresholds.json、template.json）。
# 若图纸显式声明为 inch/feet/cm，坐标数量级会差 25.4 倍，阈值全部失配——
# 与其"看起来能跑但结论全错"，不如 fail-closed 报出来（盲区 18）。
_INSUNITS_CN = {0: "未声明", 1: "英寸", 2: "英尺", 4: "毫米", 5: "厘米", 6: "米"}


def check_units(doc):
    """检查 DXF 的 $INSUNITS 是否与"按毫米建模"一致。

    返回 (ok, message)：
      ok=True  → 可继续（0=未声明按毫米处理，并给出提示）
      ok=False → 单位非毫米，必须先换算，否则阈值全部失配
    """
    try:
        code = int(doc.header.get("$INSUNITS", 0) or 0)
    except Exception:
        code = 0
    name = _INSUNITS_CN.get(code, "码 %s" % code)
    if code in (0, 4):
        note = "" if code == 4 else "（未声明单位，按毫米处理）"
        return True, "单位 %s%s" % (name, note)
    return False, ("图纸单位是 %s（$INSUNITS=%s），本工具按毫米建模，"
                   "阈值与纸张尺寸都会失配；请先换算为毫米再审核" % (name, code))


# ---------------- G10：图框必须切得出来（2026-11-26 留出集逼出来的） ----------------
# 实测（留出集 测试例子批次2）：9 组 18 张内部图纸，图框切分 **0/18**。
# 原因是那批图纸的图框画在 `图框` 图层的**散线**上，而开发集是 `图框层` 的**块引用**。
# 旧行为：切出 0 个图框仍然生成"图框 0 / 零件 0 / 发现 0"的报告 —— 看起来正常，
# 实际什么都没审。这是典型的 silent degradation（方案 §7.5）。
# 现在：切不出图框就 fail-closed，并把"为什么"和"改哪个配置"写进错误信息。
def require_frames(frames, doc=None):
    """图框切分为 0 → 抛错，附可操作的诊断。"""
    if frames:
        return
    import settings as _settings
    tpl = _settings.template().get("frame") or {}
    layers, inserts, names = [], 0, []
    if doc is not None:
        try:
            layers = [l.dxf.name for l in doc.layers][:12]
            ins = [e for e in doc.modelspace() if e.dxftype() == "INSERT"]
            inserts = len(ins)
            seen = []
            for e in ins:
                n = (e.dxf.get("name", "") or "")[:24]
                if n not in seen:
                    seen.append(n)
            names = seen[:5]
        except Exception:                      # noqa: BLE001
            pass
    raise RuntimeError(
        "未识别到图框（0 个），已停止 —— 不生成空报告。\n"
        "  当前模板配置：图框图层=%r，块名关键字=%r，排除关键字=%r\n"
        "  本图实际：INSERT %d 个%s；图层=%s\n"
        "  常见原因：① 图框是散线绘制而非块引用；② 图框图层名不同；"
        "③ 块名不含关键字。\n"
        "  处理：改 config/template.json 的 frame 段（图层/关键字/纸张），"
        "或为该制图规范补一个识别策略。"
        % (tpl.get("layer"), tpl.get("block_keywords"),
           tpl.get("exclude_keywords"), inserts,
           ("（%s）" % "、".join(names)) if names else "",
           "、".join(layers) or "—"))
