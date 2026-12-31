"""Stable application feedback and safe log messages."""

MESSAGES = {
    "EDIT_REASON": "请填写修改原因。",
    "NO_CHANGE": "内容没有改变，未创建新版本。",
    "NO_UNDO": "该行没有可撤销的修改。",
    "BAD_REPLACEMENT": "图片无效。请选择不超过 2 MiB、400 万像素的有效 PNG 或 JPEG。",
    "STALE_PLAN": "复核决定已变化，请重新确认导出。",
    "SOURCE_UNREADABLE": "无法读取此 Parquet 文件。请检查格式、文件内容及访问权限。",
    "SOURCE_CHANGED": "源文件在导入期间发生变化。请稳定文件后重新导入。",
    "FILE_TOO_LARGE": "源文件超过 25 MiB。请选择更小的 Parquet 文件。",
    "ROW_COUNT_INVALID": "文件应包含 1–1,000 行，且实际行数须与元数据一致。",
    "SCHEMA_INVALID": "字段必须恰好为 id、text、image_base64，各出现一次。",
    "COLUMN_TYPE_INVALID": "三个字段都必须是 Parquet 字符串。",
    "ID_INVALID": "ID 不能为空值或全空白。",
    "SNAPSHOT_WRITE_FAILED": "无法保存本地快照。请检查应用数据目录权限和剩余空间。",
    "SNAPSHOT_UNAVAILABLE": "该次检查的快照缺失、损坏或已改变。请恢复快照或重新导入。",
    "STORAGE_FAILED": "无法访问或更新本地数据库。请检查目录权限、剩余空间后重试。",
    "CHECK_FAILED": "检查中止，未保存本次检查。请重试。",
    "DATASET_NOT_FOUND": "找不到已受理的文件。请重新导入。",
    "SCAN_NOT_FOUND": "找不到指定的完整检查。",
    "ROW_NOT_FOUND": "找不到该检查中的异常行。",
    "REASON_REQUIRED": "排除此行时，请填写非空白理由。",
    "STATE_INVALID": "请选择待定、保留或排除。",
    "PATH_CONFLICT": "目标已存在或与受保护位置冲突。请选择其他目录，或重新发起导出。",
    "PARQUET_WRITE_FAILED": "无法写入 Parquet 副本。请检查目标目录权限和剩余空间。",
    "REPORT_FAILED": "无法写入或验证 HTML 报告，请检查目录后重试。",
    "MANIFEST_WRITE_FAILED": "无法写入 JSON 审计清单。请检查目标目录权限和剩余空间。",
    "OUTPUT_VERIFY_FAILED": "导出文件重读校验失败。请检查目标目录后重试。",
    "PUBLISH_FAILED": "无法发布导出文件。请检查目录可写性、磁盘空间和文件占用后重试。",
    "LOG_PENDING": "导出文件已生成，操作日志将在重启时补记。",
    "TASK_INTERRUPTED": "上次运行中断，任务未完成。",
    "APP_IN_USE": "DataScope 已在使用此应用数据目录，请关闭另一个窗口后重试。",
}


class DataScopeError(Exception):
    """A user-facing failure with a code safe to put in operation logs."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{MESSAGES[code]} {detail}".strip())
