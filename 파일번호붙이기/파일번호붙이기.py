# -*- coding: utf-8 -*-
"""
파일 번호 붙이기 (바이낸스 봇과 별개인 독립 프로그램)

- 파일을 넣으면 '수정한 날짜' 순서(또는 '프로그램에 올린 순서')대로 정렬해서
  파일 이름 앞에 1. 2. 3. ... 처럼 번호(앞머리)를 자동으로 붙인다.
- 앞머리 칸에 "1. " 를 쓰면  1. / 2. / 3.
              "01_" 를 쓰면  01_ / 02_ / 03_
              "삼성-1 " 을 쓰면 삼성-1 / 삼성-2 ...   (앞머리 안의 첫 숫자가 증가)
- 바꾸기 전에 미리보기로 확인, 바꾼 뒤엔 [되돌리기] 가능.
- 목록에서 파일을 누르면 오른쪽에 미리보기 (그림·PDF 첫 장·글자 파일).
  목록에도 작은 그림이 보이고, 두 번 누르면 크게 보기 창 (← → 로 앞뒤 파일, PDF 는 쪽 넘기기).
- 필요한 라이브러리(tkinterdnd2, pillow, pymupdf)는 없으면 처음 실행할 때 자동 설치를 시도함.
  설치가 안 돼도 [파일 추가] / [폴더 추가] 버튼으로 똑같이 쓸 수 있음.
"""
import os
import re
import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

def _ensure(pip_name, importer):
    """라이브러리를 불러온다. 없으면 자동 설치를 한 번 시도하고, 그래도 안 되면 None."""
    try:
        return importer()
    except Exception:
        pass
    try:
        import subprocess, sys, importlib, site
        subprocess.run([sys.executable, "-m", "pip", "install", "--user", "-q",
                        "--disable-pip-version-check", pip_name], timeout=300, check=True)
        importlib.invalidate_caches()
        user_site = site.getusersitepackages()
        if user_site not in sys.path:
            sys.path.append(user_site)
        return importer()
    except Exception:
        return None


def _imp_dnd():
    from tkinterdnd2 import TkinterDnD, DND_FILES
    return TkinterDnD, DND_FILES


def _imp_pil():
    from PIL import Image, ImageTk
    return Image, ImageTk


def _imp_fitz():
    try:
        import pymupdf as fitz  # PyMuPDF (PDF 첫 장 미리보기)
    except ImportError:
        import fitz  # 예전 버전 PyMuPDF
    return fitz


TkinterDnD, DND_FILES = _ensure("tkinterdnd2", _imp_dnd) or (None, None)
DND_OK = TkinterDnD is not None
_pil = _ensure("pillow", _imp_pil)
Image, ImageTk = _pil if _pil else (None, None)
fitz = _ensure("pymupdf", _imp_fitz)

IMG_EXT = {".png", ".gif", ".jpg", ".jpeg", ".jfif", ".jpe", ".pjpeg", ".pjp",
           ".bmp", ".webp", ".tif", ".tiff", ".ico"}
TXT_EXT = {".txt", ".csv", ".md", ".log", ".json", ".ini", ".py", ".bat", ".xml",
           ".html", ".htm", ".css", ".js", ".srt", ".cfg", ".yaml", ".yml"}
PREVIEW_W, PREVIEW_H = 340, 420
THUMB = 56  # 목록 작은 그림 크기


class NoPreview(Exception):
    """미리보기를 만들 수 없을 때 (이유를 글로 담음)."""


def render_image(path, max_w, max_h, page=0):
    """파일을 max_w x max_h 안에 맞는 그림(tk PhotoImage)으로 만든다.
    반환: (그림, PDF면 전체 쪽수 / 아니면 None). 안 되면 NoPreview."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        if fitz is None:
            raise NoPreview("PDF 미리보기는 pymupdf 가 있어야 됩니다 (자동 설치 실패).")
        doc = fitz.open(path)
        try:
            n = doc.page_count
            pg = doc[max(0, min(page, n - 1))]
            zoom = min(max_w / pg.rect.width, max_h / pg.rect.height)
            pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
            return tk.PhotoImage(data=pix.tobytes("ppm")), n
        finally:
            doc.close()
    if ext in IMG_EXT:
        if Image is not None:
            im = Image.open(path)
            try:
                im.seek(0)
            except Exception:
                pass
            try:  # 휴대폰 사진이 옆으로 누워 보이지 않게
                from PIL import ImageOps
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            im = im.convert("RGBA") if im.mode not in ("RGB", "RGBA") else im
            r = min(max_w / im.width, max_h / im.height)
            size = (max(1, int(im.width * r)), max(1, int(im.height * r)))
            im = im.resize(size, Image.LANCZOS)
            return ImageTk.PhotoImage(im), None
        if ext in (".png", ".gif"):
            ph = tk.PhotoImage(file=path)
            k = max(1, -(-ph.width() // max_w), -(-ph.height() // max_h))
            return (ph.subsample(k, k) if k > 1 else ph), None
        raise NoPreview("이 그림은 pillow 가 있어야 보입니다 (자동 설치 실패).")
    raise NoPreview("이 종류는 그림으로 볼 수 없습니다. [📂 열기]로 확인하세요.")


def can_render(path):
    return os.path.splitext(path)[1].lower() in IMG_EXT | {".pdf"}


class Viewer(tk.Toplevel):
    """크게 보기 창. ◀ ▶ (또는 키보드 ← →) 로 목록의 앞/뒤 파일, PDF 는 쪽 넘기기."""

    def __init__(self, app, path):
        super().__init__(app.root)
        self.app, self.path, self.page, self.pages = app, path, 0, None
        self.photo = None
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{int(sw * 0.8)}x{int(sh * 0.85)}+{int(sw * 0.1)}+{int(sh * 0.05)}")
        bar = ttk.Frame(self, padding=4)
        bar.pack(fill="x")
        ttk.Button(bar, text="◀ 앞 파일", command=lambda: self.step_file(-1)).pack(side="left")
        ttk.Button(bar, text="뒤 파일 ▶", command=lambda: self.step_file(1)).pack(side="left", padx=4)
        self.pg_prev = ttk.Button(bar, text="◁ 앞 쪽", command=lambda: self.step_page(-1))
        self.pg_next = ttk.Button(bar, text="뒤 쪽 ▷", command=lambda: self.step_page(1))
        self.title_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.title_var).pack(side="left", padx=12)
        ttk.Button(bar, text="📂 열기", command=lambda: open_path(self.path)).pack(side="right")
        self.canvas = tk.Label(self, bg="#222", anchor="center")
        self.canvas.pack(fill="both", expand=True)
        self.bind("<Left>", lambda e: self.step_file(-1))
        self.bind("<Right>", lambda e: self.step_file(1))
        self.bind("<Prior>", lambda e: self.step_page(-1))   # Page Up
        self.bind("<Next>", lambda e: self.step_page(1))     # Page Down
        self.bind("<Escape>", lambda e: self.destroy())
        self._after = None
        self.canvas.bind("<Configure>", lambda e: self._later())
        self.focus_set()
        self.after(50, self.draw)

    def _later(self):
        if self._after:
            self.after_cancel(self._after)
        self._after = self.after(150, self.draw)

    def draw(self):
        self._after = None
        if not self.winfo_exists():
            return
        w = max(100, self.canvas.winfo_width() - 10)
        h = max(100, self.canvas.winfo_height() - 10)
        name = os.path.basename(self.path)
        try:
            self.photo, self.pages = render_image(self.path, w, h, self.page)
            self.canvas.configure(image=self.photo, text="")
        except NoPreview as ex:
            self.photo, self.pages = None, None
            self.canvas.configure(image="", text=str(ex), fg="white")
        except Exception as ex:
            self.photo, self.pages = None, None
            self.canvas.configure(image="", text=f"열 수 없음: {ex}", fg="white")
        if self.pages:
            self.pg_prev.pack(side="left", padx=(12, 0))
            self.pg_next.pack(side="left", padx=4)
            name += f"   ({self.page + 1} / {self.pages} 쪽)"
        else:
            self.pg_prev.pack_forget()
            self.pg_next.pack_forget()
        self.title(name)
        self.title_var.set(name)

    def step_page(self, d):
        if self.pages and 0 <= self.page + d < self.pages:
            self.page += d
            self.draw()

    def step_file(self, d):
        items = list(self.app.tree.get_children())
        if self.path not in items:
            return
        i = items.index(self.path) + d
        if 0 <= i < len(items):
            self.path, self.page = items[i], 0
            self.app.tree.selection_set([self.path])
            self.app.tree.see(self.path)
            self.draw()


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def open_path(path, select=False):
    """기본 프로그램으로 열기 / 탐색기에서 위치 보기."""
    import subprocess, sys
    try:
        if sys.platform.startswith("win"):
            if select:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path] if select else ["open", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path) if select else path])
    except Exception as ex:
        messagebox.showerror("오류", f"열 수 없습니다:\n{ex}")


NUM_RE = re.compile(r"\d+")


def make_prefix(template, index):
    """앞머리 틀 안의 첫 숫자를 시작 번호로 보고 index 만큼 더한다 (자릿수 유지)."""
    m = NUM_RE.search(template)
    if not m:  # 숫자가 없으면 끝에 번호를 붙임: "삼성" -> "삼성1", "삼성2"
        return f"{template}{index + 1}"
    start = int(m.group())
    width = len(m.group())
    num = str(start + index).zfill(width)
    return template[:m.start()] + num + template[m.end():]


def strip_old_prefix(name, template):
    """예전에 같은 모양으로 붙인 번호를 떼어낸다 (다시 돌릴 때 '1. 2. 삼성' 처럼 겹치지 않게)."""
    m = NUM_RE.search(template)
    if m:
        pat = re.escape(template[:m.start()]) + r"\d+" + re.escape(template[m.end():])
    else:
        pat = re.escape(template) + r"\d+"
    return re.sub("^" + pat, "", name, count=1)


def rename_all(pairs):
    """[(원래, 새)] 를 한꺼번에 바꾼다. 1단계 임시 이름 -> 2단계 최종 이름 (이름이 서로 엇갈려도 안전).
    중간에 실패하면 원래대로 되돌리고 예외를 다시 던진다. 반환: [(새, 원래), ...]"""
    done, temps = [], []
    try:
        for i, (src, dst) in enumerate(pairs):
            tmp = os.path.join(os.path.dirname(src), f"__번호임시_{os.getpid()}_{i}__")
            os.rename(src, tmp)
            temps.append((tmp, src, dst))
        for tmp, src, dst in temps:
            os.rename(tmp, dst)
            done.append((dst, src))
    except Exception:
        for dst, src in done:
            try: os.rename(dst, src)
            except Exception: pass
        for tmp, src, dst in temps:
            if os.path.exists(tmp):
                try: os.rename(tmp, src)
                except Exception: pass
        raise
    return done


class App:
    def __init__(self, root):
        self.root = root
        root.title("파일 번호 붙이기")
        root.geometry("1300x680")
        self.files = []        # 전체 경로 목록
        self.last_undo = []    # [(새 경로, 원래 경로), ...]

        top = ttk.Frame(root, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="앞머리:").pack(side="left")
        self.prefix_var = tk.StringVar(value="1. ")
        e = ttk.Entry(top, textvariable=self.prefix_var, width=14)
        e.pack(side="left", padx=(2, 12))
        ttk.Label(top, text="순서:").pack(side="left")
        self.order_var = tk.StringVar(value="오래된 것 먼저")
        cb = ttk.Combobox(top, textvariable=self.order_var, state="readonly", width=16,
                          values=["오래된 것 먼저", "최신 것 먼저", "프로그램에 올린 순서"])
        cb.pack(side="left", padx=(2, 12))
        self.strip_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="이미 붙은 번호는 떼고 다시 붙이기",
                        variable=self.strip_var).pack(side="left")
        self.thumb_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="목록에 그림 보기",
                        variable=self.thumb_var).pack(side="left", padx=(12, 0))
        for v in (self.prefix_var, self.order_var, self.strip_var, self.thumb_var):
            v.trace_add("write", lambda *a: self.refresh())

        btns = ttk.Frame(root, padding=(8, 0))
        btns.pack(fill="x")
        ttk.Button(btns, text="📄 파일 추가", command=self.add_files).pack(side="left")
        ttk.Button(btns, text="📁 폴더 추가", command=self.add_folder).pack(side="left", padx=4)
        ttk.Button(btns, text="선택 빼기", command=self.remove_selected).pack(side="left", padx=4)
        ttk.Button(btns, text="▲ 위로", command=lambda: self.move_selected(-1)).pack(side="left", padx=(12, 0))
        ttk.Button(btns, text="▼ 아래로", command=lambda: self.move_selected(1)).pack(side="left", padx=4)
        ttk.Button(btns, text="목록 비우기", command=self.clear).pack(side="left", padx=4)
        ttk.Button(btns, text="↩ 되돌리기", command=self.undo).pack(side="right")
        ttk.Button(btns, text="✅ 이름 바꾸기", command=self.apply).pack(side="right", padx=4)

        body = ttk.PanedWindow(root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=8)
        left = ttk.Frame(body)
        body.add(left, weight=3)
        cols = ("no", "date", "old", "new")
        self.style = ttk.Style(root)
        self.tree = ttk.Treeview(left, columns=cols, show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="그림")
        self.tree.column("#0", width=THUMB + 20, stretch=False, anchor="center")
        self.thumbs = {}  # (경로, 수정시각, 크기) -> 작은 그림 (다시 안 만들게 보관)
        for c, t, w in (("no", "순서", 50), ("date", "수정한 날짜", 170),
                        ("old", "지금 이름", 260), ("new", "바뀔 이름", 280)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_preview())
        self.tree.bind("<Double-1>", lambda e: self.view_big())
        self.tree.bind("<Return>", lambda e: self.view_big())

        # 오른쪽 미리보기
        right = ttk.LabelFrame(body, text=" 미리보기 ", padding=6)
        body.add(right, weight=1)
        self.pv_info = tk.StringVar(value="목록에서 파일을 누르면 여기에 보입니다.")
        ttk.Label(right, textvariable=self.pv_info, wraplength=PREVIEW_W - 40,
                  justify="left").pack(fill="x")
        pb = ttk.Frame(right)
        pb.pack(fill="x", pady=4)
        ttk.Button(pb, text="🖼 크게 보기", command=self.view_big).pack(side="left")
        ttk.Button(pb, text="📂 열기", command=self.open_selected).pack(side="left", padx=4)
        ttk.Button(pb, text="🔍 위치 보기",
                   command=lambda: self.open_selected(select=True)).pack(side="left", padx=4)
        self.pv_area = ttk.Frame(right, width=PREVIEW_W, height=PREVIEW_H)
        self.pv_area.pack(fill="both", expand=True)
        self.pv_img_label = ttk.Label(self.pv_area, anchor="center", cursor="hand2")
        self.pv_img_label.bind("<Button-1>", lambda e: self.view_big())
        self.pv_text = tk.Text(self.pv_area, wrap="word", width=40, height=20)
        self.pv_photo = None  # 그림이 사라지지 않게 참조 보관

        hint = "파일을 이 창에 끌어다 놓거나 [파일 추가]를 누르세요." if DND_OK else \
               "[파일 추가] / [폴더 추가] 로 넣으세요. (끌어다 놓기: pip install tkinterdnd2)"
        self.status = tk.StringVar(value=hint)
        ttk.Label(root, textvariable=self.status, padding=(8, 0, 8, 8)).pack(fill="x")

        if DND_OK:
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self.on_drop)

    # ---------- 파일 넣기 ----------
    def _add(self, paths):
        """넣은 순서 그대로 목록 끝에 붙인다 (이미 있는 파일은 원래 자리 유지).
        폴더를 넣으면 그 안 파일은 이름 순으로."""
        have = set(self.files)
        for p in paths:
            if os.path.isdir(p):
                subs = sorted((os.path.join(p, n) for n in os.listdir(p)),
                              key=lambda x: os.path.basename(x).lower())
                items = [x for x in subs if os.path.isfile(x)]
            else:
                items = [p]
            for fp in items:
                if os.path.isfile(fp):
                    fp = os.path.abspath(fp)
                    if fp not in have:
                        self.files.append(fp)
                        have.add(fp)
        self.refresh()

    def move_selected(self, d):
        """고른 파일을 위/아래로 옮긴다 (자동으로 '프로그램에 올린 순서' 로 바뀜)."""
        sel = list(self.tree.selection())
        if not sel:
            return
        order = list(self.tree.get_children())  # 지금 화면에 보이는 순서에서 출발
        idx = sorted(order.index(f) for f in sel)
        if (d < 0 and idx[0] == 0) or (d > 0 and idx[-1] == len(order) - 1):
            return
        for i in (idx if d < 0 else reversed(idx)):
            order[i], order[i + d] = order[i + d], order[i]
        self.files = order
        if self.order_var.get() != "프로그램에 올린 순서":
            self.order_var.set("프로그램에 올린 순서")  # trace 로 refresh 됨
        else:
            self.refresh()
        self.tree.selection_set(sel)
        self.tree.see(sel[0])

    def add_files(self):
        self._add(filedialog.askopenfilenames(title="번호 붙일 파일 고르기"))

    def add_folder(self):
        d = filedialog.askdirectory(title="폴더 고르기 (안의 파일 전부)")
        if d:
            self._add([d])

    def on_drop(self, event):
        self._add(self.root.tk.splitlist(event.data))

    def remove_selected(self):
        rm = set(self.tree.selection())
        self.files = [f for f in self.files if f not in rm]
        self.refresh()

    def clear(self):
        self.files = []
        self.refresh()

    # ---------- 미리보기 ----------
    def plan(self):
        self.files = [f for f in self.files if os.path.isfile(f)]
        mode = self.order_var.get()
        if mode == "프로그램에 올린 순서":
            ordered = list(self.files)
        else:
            ordered = sorted(self.files, key=lambda f: (os.path.getmtime(f), os.path.basename(f)),
                             reverse=(mode == "최신 것 먼저"))
        tpl = self.prefix_var.get()
        out = []
        for i, f in enumerate(ordered):
            name = os.path.basename(f)
            base = strip_old_prefix(name, tpl) if self.strip_var.get() else name
            out.append((f, make_prefix(tpl, i) + base))
        return out

    def thumb(self, f):
        """목록용 작은 그림. 한 번 만든 건 보관해서 다시 쓴다. 못 만들면 None."""
        if not can_render(f):
            return None
        st = os.stat(f)
        key = (f, st.st_mtime, st.st_size)
        if key not in self.thumbs:
            try:
                self.thumbs[key] = render_image(f, THUMB, THUMB)[0]
            except Exception:
                self.thumbs[key] = None
        return self.thumbs[key]

    def refresh(self, keep=None):
        keep = list(self.tree.selection()) if keep is None else keep
        self.tree.delete(*self.tree.get_children())
        show = self.thumb_var.get()
        self.style.configure("Treeview", rowheight=THUMB + 6 if show else 22)
        self.tree.column("#0", width=THUMB + 20 if show else 0, minwidth=0)
        for i, (f, new) in enumerate(self.plan(), 1):
            dt = datetime.datetime.fromtimestamp(os.path.getmtime(f)).strftime("%Y-%m-%d %H:%M:%S")
            img = self.thumb(f) if show else None
            self.tree.insert("", "end", iid=f, values=(i, dt, os.path.basename(f), new),
                             **({"image": img} if img else {}))
        if self.files:
            self.status.set(f"{len(self.files)}개 파일. 미리보기 확인 후 [이름 바꾸기]를 누르세요.")
        keep = [k for k in keep if self.tree.exists(k)]
        if keep:
            self.tree.selection_set(keep)
        else:
            self.show_preview()

    # ---------- 파일 미리보기 ----------
    def _selected_file(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def open_selected(self, select=False):
        f = self._selected_file()
        if f and os.path.exists(f):
            open_path(f, select=select)

    def show_preview(self):
        f = self._selected_file()
        self.pv_img_label.pack_forget()
        self.pv_text.pack_forget()
        self.pv_photo = None
        if not f or not os.path.isfile(f):
            self.pv_info.set("목록에서 파일을 누르면 여기에 보입니다.")
            return
        st = os.stat(f)
        dt = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        info = f"{os.path.basename(f)}\n크기: {human_size(st.st_size)}   수정: {dt}"
        ext = os.path.splitext(f)[1].lower()
        msg = ""
        try:
            if ext in IMG_EXT:
                msg = self._show_image(f)
            elif ext == ".pdf":
                msg = self._show_pdf(f)
            elif ext in TXT_EXT:
                self._show_text(f)
            else:
                msg = "이 종류는 미리보기가 안 됩니다. [📂 열기] 또는 두 번 누르기로 확인하세요."
        except Exception as ex:
            msg = f"미리보기 실패: {ex}"
        self.pv_info.set(info + ("\n" + msg if msg else ""))

    def _put_photo(self, photo):
        self.pv_photo = photo
        self.pv_img_label.configure(image=photo)
        self.pv_img_label.pack(fill="both", expand=True)

    def _show_image(self, f):
        try:
            photo, n = render_image(f, PREVIEW_W, PREVIEW_H)
        except NoPreview as ex:
            return str(ex)
        self._put_photo(photo)
        tip = "그림을 누르거나 두 번 누르면 크게 보기"
        return f"PDF 첫 장 ({n}쪽 중) · {tip}" if n else tip

    _show_pdf = _show_image

    def view_big(self):
        f = self._selected_file()
        if not f or not os.path.isfile(f):
            return
        if can_render(f):
            Viewer(self, f)
        else:
            open_path(f)  # 그림으로 못 보는 종류는 기본 프로그램으로

    def _show_text(self, f):
        with open(f, "rb") as fh:
            raw = fh.read(20000)
        for enc in ("utf-8-sig", "cp949", "latin-1"):
            try:
                txt = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        self.pv_text.configure(state="normal")
        self.pv_text.delete("1.0", "end")
        self.pv_text.insert("1.0", txt)
        self.pv_text.configure(state="disabled")
        self.pv_text.pack(fill="both", expand=True)

    # ---------- 실제로 바꾸기 ----------
    def apply(self):
        plan = [(f, os.path.join(os.path.dirname(f), new)) for f, new in self.plan()
                if os.path.basename(f) != new]
        if not plan:
            messagebox.showinfo("알림", "바꿀 파일이 없습니다.")
            return
        bad = re.compile(r'[\\/:*?"<>|]')
        if bad.search(self.prefix_var.get()):
            messagebox.showerror("오류", '앞머리에 \\ / : * ? " < > | 는 쓸 수 없습니다.')
            return
        targets = [n for _, n in plan]
        srcs = {os.path.normcase(f) for f, _ in plan}
        if len({os.path.normcase(t) for t in targets}) != len(targets):
            messagebox.showerror("오류", "바뀔 이름이 서로 겹칩니다. 앞머리를 확인하세요.")
            return
        for t in targets:  # 목록 밖의 다른 파일을 덮어쓰지 않게
            if os.path.exists(t) and os.path.normcase(t) not in srcs:
                messagebox.showerror("오류", f"이미 같은 이름의 파일이 있습니다:\n{t}")
                return
        if not messagebox.askyesno("확인", f"{len(plan)}개 파일 이름을 바꿀까요?"):
            return
        try:
            done = rename_all(plan)
        except Exception as ex:
            messagebox.showerror("오류", f"이름 바꾸기 실패, 원래대로 되돌렸습니다:\n{ex}")
            self.refresh()
            return
        self.last_undo = done
        moved = {src: dst for dst, src in done}
        sel = [moved.get(k, k) for k in self.tree.selection()]
        self.files = [moved.get(f, f) for f in self.files]
        self.refresh(keep=sel)
        self.status.set(f"✅ {len(done)}개 이름 바꿈. 잘못됐으면 [되돌리기].")

    def undo(self):
        if not self.last_undo:
            messagebox.showinfo("알림", "되돌릴 게 없습니다.")
            return
        try:
            back = dict(rename_all([(dst, src) for dst, src in self.last_undo]))
        except Exception as ex:
            messagebox.showerror("오류", f"되돌리기 실패:\n{ex}")
            return
        back = {src: dst for dst, src in back.items()}
        sel = [back.get(k, k) for k in self.tree.selection()]
        self.files = [back.get(f, f) for f in self.files]
        self.last_undo = []
        self.refresh(keep=sel)
        self.status.set(f"↩ {len(back)}개 원래 이름으로 되돌림.")


def main():
    root = TkinterDnD.Tk() if DND_OK else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
