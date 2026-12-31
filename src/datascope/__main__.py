"""Start the DataScope GUI with a single process per local data directory."""

import tkinter as tk
from tkinter import messagebox

from .desktop import Desktop
from .errors import DataScopeError
from .workspace import Workspace, default_data_root, workspace_lock


def main():
    root = tk.Tk()
    data_root = default_data_root()
    try:
        with workspace_lock(data_root):
            Desktop(root, lambda: Workspace(data_root))
            root.mainloop()
    except DataScopeError as exc:
        root.withdraw()
        messagebox.showerror("无法启动 DataScope", str(exc), parent=root)
        root.destroy()


if __name__ == "__main__":
    main()
