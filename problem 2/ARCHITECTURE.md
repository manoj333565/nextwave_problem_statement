# System Architecture — HardwareGPT

## 1. Architectural Principles

1. **Strict Separation of Inspection & Reasoning:** The LLM never touches `subprocess`, filesystem paths, or raw shell strings. It only selects high-level, validated inspection tools exposed by the `ToolRegistry`.
2. **UI-Agnostic Core:** The inspection engine, security layer, and LangGraph agent expose clean Python services consumed identically by the Rich CLI, FastAPI server, and Streamlit web UI.
3. **Structured Evidence First:** Raw command output is parsed and normalized into Pydantic models *before* answer synthesis, attaching provenance (`EvidenceRecord`) to every claim.
4. **Relevance Routing & Minimal Inspection:** Rather than running every system probe on every turn, the agent inspects only the hardware domains needed for the user's question and reuses non-stale cached snapshots across follow-ups.

---

## 2. Twelve-Component Layered Architecture

```text
+-----------------------------------------------------------------------+
| 1. User Interface Layer (Rich CLI / Streamlit Web UI / FastAPI)       |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
| 2. Conversation Manager (Session State, History, TTL Cache Control)   |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
| 3. LangGraph Agent (Intent Routing, Follow-up Resolution, Synthesis)  |
+-------------------+-------------------------------+-------------------+
                    |                               ^
         Tool Calls |                               | Validated Schemas
                    v                               | & EvidenceRecords
+---------------------------------------------------+-------------------+
| 4. Tool Registry (Allow-listed Tools, Schema Binding, Audit Hooks)    |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
| 5. Security & Permission Layer                                        |
|    - Argument/Path Validation  - Safe Subprocess Runner (shell=False) |
|    - Timeouts & Byte Caps      - Permission Checks & Privacy Redact   |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
| 6. Hardware Inspection Engine (6 Domain Inspectors + Multi-Fallback)  |
|    [CPU]  [Memory]  [Storage]  [GPU]  [Motherboard/BIOS]  [System]    |
+-------------------+-------------------------------+-------------------+
                    |                               |
                    v                               v
+----------------------------------+  +---------------------------------+
| 7. Hardware Output Parsers       |  | 9. Evidence & Source Tracking   |
|    (lscpu, lsblk, free, lspci,   |  |    (source, timestamp, status,  |
|     dmidecode, /proc, /sys)      |  |     permission, confidence)     |
+-------------------+--------------+  +----------------+----------------+
                    |                                  |
                    +----------------+-----------------+
                                     v
+-----------------------------------------------------------------------+
| 8. Pydantic Data Models (Normalized Typed Hardware Contracts)         |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
| 10. Answer Generation Layer (Grounded Facts / Inferences / Unknowns)  |
+-----------------------------------------------------------------------+

Cross-Cutting:
- 11. Logging & Error Handling (Structured sanitized logs, typed errors)
- 12. Test & Evaluation Framework (Fixtures, mocks, security & eval tests)
```

---

## 3. Core Workflow & Relevance Routing (LangGraph)

```text
[User Question]
       |
       v
+--------------------+
| analyze_intent     |  Resolves follow-ups ("it", "what about GPU?")
| & check_cache      |  Maps query -> required domains (cpu/mem/disk/gpu/mobo/sys)
+---------+----------+  Checks snapshot freshness against TTL policy
          |
          +---(All required domains fresh in cache)---------------+
          |                                                       |
          v (Missing or stale domains)                            |
+--------------------+                                            |
| select_tools       |  LLM tool-calling OR deterministic router  |
+---------+----------+  Produces validated ToolCall requests      |
          |                                                       |
          v                                                       |
+--------------------+                                            |
| execute_tools      |  Passes through ToolRegistry -> Security   |
| (ToolRegistry)     |  Runs Inspectors -> Parsers -> Pydantic    |
+---------+----------+  Updates HardwareSnapshot + Evidence       |
          |                                                       |
          +<------------------------------------------------------+
          |
          v
+--------------------+
| synthesize_answer  |  Applies PrivacyFilter (if cloud LLM)
|                    |  Generates answer strictly from Evidence
|                    |  Separates Confirmed / Inference / Unknown
+---------+----------+
          |
          v
[AnswerPayload: text + structured evidence + missing/permission notices]
```

### Why Hybrid Routing + LLM Tool Calling?
- The LLM is bound exclusively to domain-level inspection tools (`inspect_cpu`, `inspect_memory`, `inspect_storage`, `inspect_gpu`, `inspect_motherboard`, `inspect_system`, `inspect_all_hardware`) plus an explicit `refresh: bool` parameter.
- A deterministic pre-check/guard validates tool arguments, prevents duplicate calls within the same turn, and allows deterministic offline execution with the `MockLLMProvider` for automated evaluation of routing accuracy.

---

## 4. Hardware Inspection & Multi-Source Fallback Strategy

Every inspector combines multiple Linux sources in priority order so missing utilities or restricted permissions degrade gracefully without guessing.

| Inspector | Primary Sources | Fallback Sources | Key Fields | Privilege Sensitivity |
| :--- | :--- | :--- | :--- | :--- |
| **CPU** | `lscpu -J` | `lscpu` (text), `/proc/cpuinfo`, `/sys/devices/system/cpu`, `psutil.cpu_freq/count` | Vendor, model, arch, physical/logical cores, min/max/cur MHz, VT-x/AMD-V flags | Unprivileged |
| **Memory** | `free -b`, `/proc/meminfo`, `psutil.virtual_memory` | `/sys/devices/system/memory` | Total/available/used/percent; DIMM slots, type (DDR4/5), speed, max capacity (`dmidecode -t memory`) | Usage: Unprivileged; Slots/Max: Often root (`dmidecode`) |
| **Storage** | `lsblk -J -b -o NAME,MODEL,SIZE,ROTA,TRAN,TYPE,FSTYPE,MOUNTPOINT,PKNAME` | `/sys/block/*/queue/rotational`, `/sys/block/*/device/model`, `psutil.disk_partitions/usage` | Disk model, size, SSD vs HDD, NVMe vs SATA vs eMMC, partitions, FS, mountpoints, free space | Unprivileged (some model strings may need sysfs fallback) |
| **GPU** | `lspci -nnk` / `lspci -vmm` (VGA/3D/Display) | `/sys/class/drm/card*/device/{vendor,device,uevent}`, `mem_info_vram_total` | Vendor, model, integrated vs dedicated heuristic, kernel driver, VRAM if exposed | Unprivileged (VRAM often unavailable for iGPU) |
| **Motherboard & BIOS** | `/sys/class/dmi/id/*` (`board_vendor`, `board_name`, `bios_version`, `bios_date`, `sys_vendor`, `product_name`) | `dmidecode -t baseboard`, `dmidecode -t bios` | Board manufacturer/product, system vendor, BIOS version & release date | `/sys/class/dmi/id`: Mostly unprivileged; `dmidecode`: Root |
| **System** | `/etc/os-release`, `platform.uname()`, `/proc/uptime` | `uname -a`, `psutil.boot_time()` | Distro name/version, kernel release, architecture, uptime, virtualization guest hint | Unprivileged |

---

## 5. Pydantic Data Models & Evidence Contract

Every hardware domain model embeds a `list[EvidenceRecord]` and uses `Optional[T]` (never magic defaults like `0` or `"Unknown"` for missing hardware facts):

```python
class AvailabilityStatus(str, Enum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    PERMISSION_DENIED = "permission_denied"
    TOOL_MISSING = "tool_missing"

class PermissionStatus(str, Enum):
    GRANTED = "granted"
    DENIED = "denied"
    NOT_APPLICABLE = "not_applicable"

class ConfidenceLevel(str, Enum):
    CONFIRMED = "confirmed"       # Directly observed from system output
    INFERRED = "inferred"         # Derived rule (e.g., ROTA=0 + nvme0n1 -> NVMe SSD)
    UNVERIFIED = "unverified"     # Cannot verify from host data

class EvidenceRecord(BaseModel):
    field_name: str
    value_summary: str | None
    source: str                   # e.g., "lsblk -J", "/sys/class/dmi/id/board_name"
    collected_at: datetime        # UTC timestamp
    availability: AvailabilityStatus
    permission: PermissionStatus
    confidence: ConfidenceLevel
    notes: str | None = None
```

### Answer Synthesis Rules
1. **Confirmed Facts:** Only cite fields backed by `CONFIRMED` or well-defined `INFERRED` `EvidenceRecord`s.
2. **Unavailable / Permission-Limited Fields:** If a required field is `UNAVAILABLE`, `TOOL_MISSING`, or `PERMISSION_DENIED`, output the explicit statement: *"I could not verify this information from the available system data."* followed by the exact reason (e.g., `dmidecode` permission denied) and safe next step.
3. **Upgrade Questions (e.g., "Can I upgrade my RAM?"):** Must break down:
   - **Confirmed:** Currently installed capacity, and (if available) populated/free slots & current DIMM form factor.
   - **Technical Inference:** E.g., if 1 of 2 slots holds 16 GB and board max is verified at 64 GB, a 32 GB module fits the remaining slot.
   - **Unknown:** Any unverified board maximum, soldered RAM status, or OEM BIOS whitelist. Never extrapolate max capacity from installed RAM.

---

## 6. Conversation State, Caching & Follow-Up Design

`AgentState` (LangGraph `TypedDict` / Pydantic state) tracks:
- `session_id: str`
- `messages: Annotated[list[BaseMessage], add_messages]`
- `hardware_snapshot: HardwareSnapshot` (holds latest `CPUInfo`, `MemoryInfo`, `StorageInfo`, `GPUInfo`, `MotherboardBIOSInfo`, `SystemInfo` with per-domain `collected_at`)
- `last_inspected_domains: list[str]` (supports coreference like *"Can I upgrade it?"* right after a RAM or storage question)
- `tool_audit_trail: list[ToolExecutionRecord]`

### Freshness / TTL Policy
- **Static hardware specs** (`cpu`, `motherboard`, `storage` hardware topology): reused for `300s` unless user explicitly asks to re-check/refresh (e.g., plugged in an external USB drive -> *"refresh storage"*).
- **Dynamic metrics** (`memory` usage/available RAM, `system` uptime): reused for `30s–60s`, refreshed automatically when stale so live utilization is never misleading.

---

## 7. LLM Provider Abstraction & Privacy Architecture

```text
Agent Layer --> LLMProvider (Protocol)
                   ├── GeminiProvider (Cloud API, applies PrivacyFilter before prompt)
                   ├── OllamaProvider (100% Local, zero data leaves laptop)
                   └── MockLLMProvider (Deterministic responses & tool calls for CI/testing)
```

- **Privacy Mode (`strict` by default for cloud providers):** Before serializing `HardwareSnapshot` into a Gemini prompt, `PrivacyService` strips or masks hostnames, usernames, mount paths containing usernames (e.g., `/home/alice` -> `/home/<user>`), serial numbers, and UUIDs.
- **Local Privacy Option:** Selecting `ollama` keeps both inspection and LLM inference completely offline on the Linux laptop.
