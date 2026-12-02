"""Independent first-program replacement: browse a folder and manually keep Good files."""
from pathlib import Path
import argparse
import ctypes
import math
import sys
import time
import threading
import queue
import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import matplotlib
matplotlib.use('TkAgg')
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from viewer_core import ReviewStore, list_files, read_curve, export_good, scan_prefilter, prefilter_record, classify_record, validate_straightness
from rust_backend import BACKEND

BASE = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
matplotlib.rcParams.update({'font.family': ['Microsoft YaHei', 'DejaVu Sans'],
                            'axes.unicode_minus': False, 'font.size': 10, 'path.simplify': False})


class Viewer(tk.Tk):
    def __init__(self, state_path=None):
        if sys.platform == 'win32':
            ctypes.windll.user32.SetProcessDPIAware()
        super().__init__()
        self.title('IV Sweep-TDMS Viewer_slope · 独立人工筛选版')
        self.geometry('1440x940')
        self.minsize(1180, 900)
        self.configure(background='#e9e9e6')
        self.store = ReviewStore(state_path or BASE / 'state' / 'review.sqlite3')
        self.folder, self.files, self.good, self.current = None, [], {}, None
        self.index = -1
        self.warning_artists = []
        self.all_files, self.prefilter_records = [], {}
        self.scan_thread = None
        self.scan_cancel = threading.Event()
        self.scan_messages = queue.Queue()
        self.scan_job = None
        self.scanning = False
        self.view_mode = tk.StringVar(value='预筛通过')
        self.warning_enabled = tk.BooleanVar(value=False)
        self.warning_current = tk.StringVar(value='0')
        self.warning_pair = tk.BooleanVar(value=True)
        self.applied_warning_current = 0.0
        self.filter_summary = tk.StringVar(value='中心 ±0.1 V · Difference ≤3 · 重合差 ≤10%')
        self.straight_enabled=tk.BooleanVar(value=False)
        self.r2_min=tk.StringVar(value='0.95')
        self.bend_max=tk.StringVar(value='10')
        self.overlap_max=tk.StringVar(value='10')
        self.applied_straight=dict(enabled=False,r2_min=.95,bend_max=10.,overlap_max=10.)
        self.straight_label=tk.StringVar(value='中心 ±0.1 V：—')
        self.status = tk.StringVar(value='请选择数据文件夹')
        self.directory = tk.StringVar()
        self.filename = tk.StringVar()
        self.output = tk.StringVar(value=str(BASE / 'exports'))
        self.total = tk.StringVar(value='0')
        self.position_var = tk.StringVar(value='0')
        self.count = tk.StringVar(value='0')
        self.yield_var = tk.StringVar(value='0%')
        self.metrics = {key: tk.StringVar(value='—') for key in ('up_slope', 'up_log', 'up_r2', 'down_slope', 'down_log', 'down_r2')}
        self.pz_values = {key: tk.StringVar(value='—') for key in ('pz_up', 'pz_down', 'difference')}
        self.algorithm_label = tk.StringVar(value='中心预筛  —')
        self.overlap_label = tk.StringVar(value='中心重合差  —')
        bg, ink, muted, line, white = '#f4f6f8', '#182731', '#627480', '#dfe6eb', '#ffffff'
        self.configure(background=bg)
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('.', font=('Microsoft YaHei', 10), background=bg, foreground=ink)
        style.configure('TFrame', background=bg)
        style.configure('TLabel', background=bg)
        style.configure('Panel.TFrame', background=white)
        style.configure('Panel.TLabel', background=white)
        style.configure('Muted.TLabel', foreground=muted)
        style.configure('TButton', background=white, foreground=ink, bordercolor=line,
                        lightcolor=white, darkcolor=white, borderwidth=1, padding=(12, 8), focusthickness=2, focuscolor='#3d7cb0')
        style.map('TButton', background=[('pressed', '#d9e8f3'), ('active', '#eaf1f6')],
                  foreground=[('disabled', '#a2adb6')], bordercolor=[('focus', '#3d7cb0')])
        style.configure('Primary.TButton', background='#1c6689', foreground=white, bordercolor='#1c6689', lightcolor='#1c6689', darkcolor='#1c6689')
        style.map('Primary.TButton', background=[('disabled', '#d9e0e5'), ('pressed', '#144c67'), ('active', '#267ba0')], foreground=[('disabled', '#8997a1'), ('!disabled', white)])
        style.configure('Small.TButton', padding=(10, 5), font=('Microsoft YaHei', 9))
        style.configure('TEntry', fieldbackground=white, bordercolor=line, lightcolor=white, darkcolor=white, padding=6)
        style.configure('TCombobox', fieldbackground=white, background=white, bordercolor=line, lightcolor=white, darkcolor=white, padding=6, arrowsize=15)
        style.map('TCombobox', fieldbackground=[('readonly', white)], selectbackground=[('readonly', white)], selectforeground=[('readonly', ink)])
        self.option_add('*TCombobox*Listbox.font', ('Microsoft YaHei', 11))
        self.option_add('*TCombobox*Listbox.background', white)
        self.option_add('*TCombobox*Listbox.selectBackground', '#d9ebf7')
        self.option_add('*TCombobox*Listbox.selectForeground', ink)

        header = tk.Frame(self, bg='#142d3c', padx=24, pady=14)
        header.pack(fill='x')
        tk.Label(header, text='IV Sweep', bg='#142d3c', fg=white, font=('Segoe UI', 21, 'bold')).pack(side='left')
        tk.Label(header, text=' /  曲线筛选', bg='#142d3c', fg='#adc3d2', font=('Microsoft YaHei', 11)).pack(side='left', padx=(12, 0))
        tk.Label(header, text=BACKEND + '  ENGINE', bg='#234252', fg='#c9e1ed', padx=10, pady=4, font=('Segoe UI', 9, 'bold')).pack(side='right')

        footer = ttk.Frame(self, padding=(24, 10))
        footer.pack(side='bottom', fill='x')
        ttk.Label(footer, text='↑ ↓ 切换   ·   G 保留   ·   U 取消', style='Muted.TLabel', font=('Microsoft YaHei', 9)).pack(side='right')
        ttk.Label(footer, textvariable=self.status, style='Muted.TLabel', font=('Microsoft YaHei', 9), wraplength=760).pack(side='left')

        folderbar = ttk.Frame(self, padding=(24, 12, 24, 8))
        folderbar.pack(fill='x')
        ttk.Button(folderbar, text='打开文件夹', command=lambda: self.guard(self.choose_folder)).pack(side='left')
        self.folder_path_label = ttk.Label(folderbar, textvariable=self.directory, style='Muted.TLabel', font=('Microsoft YaHei', 9))
        self.folder_path_label.pack(side='left', padx=14, fill='x', expand=True)
        ttk.Button(folderbar, text='导出已保留', command=lambda: self.guard(self.export)).pack(side='right')
        ttk.Button(folderbar, text='导出位置…', style='Small.TButton', command=self.choose_output).pack(side='right', padx=8)

        nav = ttk.Frame(self, padding=(24, 0, 24, 14))
        nav.pack(fill='x')
        ttk.Label(nav, text='文件', style='Muted.TLabel').pack(side='left', padx=(0, 10))
        self.file_combo = ttk.Combobox(nav, textvariable=self.filename, state='readonly', height=18, width=24)
        self.file_combo.pack(side='left', fill='x', expand=True)
        self.file_combo.bind('<<ComboboxSelected>>', lambda event: self.guard(lambda: self.show_file(self.file_combo.current())))
        self.back = ttk.Button(nav, text='↑', width=3, command=lambda: self.guard(lambda: self.move(-1)))
        self.back.pack(side='left', padx=(12, 6))
        self.forward = ttk.Button(nav, text='↓', width=3, command=lambda: self.guard(lambda: self.move(1)))
        self.forward.pack(side='left', padx=(0, 14))
        self.position_entry = ttk.Entry(nav, textvariable=self.position_var, width=5, justify='center')
        self.position_entry.pack(side='left')
        self.position_entry.bind('<Return>', lambda event: self.guard(self.jump))
        ttk.Label(nav, text=' / ', style='Muted.TLabel').pack(side='left')
        ttk.Label(nav, textvariable=self.total, style='Muted.TLabel', width=6).pack(side='left')
        ttk.Button(nav, text='刷新', style='Small.TButton', command=lambda: self.guard(lambda: self.show_file(self.index))).pack(side='left', padx=(8, 0))

        filterbar = ttk.Frame(self, padding=(24, 0, 24, 8))
        filterbar.pack(fill='x')
        self.view_combo = ttk.Combobox(filterbar, textvariable=self.view_mode, state='readonly', width=17,
                                      values=['预筛通过', '已排除', '待核查', '全部'])
        self.view_combo.pack(side='left')
        self.view_combo.bind('<<ComboboxSelected>>', lambda event: self.guard(self.apply_view))
        ttk.Label(filterbar, textvariable=self.filter_summary, style='Muted.TLabel', font=('Microsoft YaHei',9)).pack(side='left', padx=12)
        self.rescan_button = ttk.Button(filterbar, text='重新预筛', style='Small.TButton', command=lambda:self.guard(self.rescan))
        self.rescan_button.pack(side='right')

        thresholds=ttk.Frame(self,padding=(24,0,24,8));thresholds.pack(fill='x')
        ttk.Label(thresholds,text='中心 ±0.1 V · 重合差 ≤ (%)').pack(side='left')
        overlap_entry=ttk.Entry(thresholds,textvariable=self.overlap_max,width=6);overlap_entry.pack(side='left',padx=(5,10))
        overlap_entry.bind('<Return>',lambda event:self.guard(self.apply_thresholds))
        ttk.Checkbutton(thresholds,text='附加直线度',variable=self.straight_enabled,command=lambda:self.guard(self.apply_thresholds)).pack(side='left')
        for label,var in [('R² ≥',self.r2_min),('弯曲偏离 ≤ (%)',self.bend_max)]:
            ttk.Label(thresholds,text=label).pack(side='left',padx=(12,5))
            entry=ttk.Entry(thresholds,textvariable=var,width=6);entry.pack(side='left')
            entry.bind('<Return>',lambda event:self.guard(self.apply_thresholds))
        ttk.Button(thresholds,text='应用阈值',style='Small.TButton',command=lambda:self.guard(self.apply_thresholds)).pack(side='left',padx=10)

        body = ttk.Frame(self, padding=(24, 0, 24, 0))
        body.pack(fill='both', expand=True)
        sidebar = ttk.Frame(body, width=356)
        sidebar.pack(side='right', fill='y', padx=(18, 0));sidebar.pack_propagate(False)
        scrollarea=ttk.Frame(sidebar);scrollarea.pack(fill='both',expand=True)
        scroll=tk.Canvas(scrollarea,bg=bg,highlightthickness=0,width=338)
        scrollbar=ttk.Scrollbar(scrollarea,orient='vertical',command=scroll.yview)
        scrollbar.pack(side='right',fill='y');scroll.pack(side='left',fill='both',expand=True)
        scroll.configure(yscrollcommand=scrollbar.set)
        side=ttk.Frame(scroll)
        content=scroll.create_window((0,0),window=side,anchor='nw')
        side.bind('<Configure>',lambda event:scroll.configure(scrollregion=scroll.bbox('all')))
        scroll.bind('<Configure>',lambda event:scroll.itemconfigure(content,width=event.width))
        cards = ttk.Frame(side)
        cards.pack(fill='x')
        self.value_labels = {}
        for col, (key, label) in enumerate([('pz_up', '中心 PZ-Up'), ('pz_down', '中心 PZ-Down')]):
            card = tk.Frame(cards, bg=white, padx=16, pady=10, highlightthickness=1, highlightbackground=line)
            card.grid(row=0, column=col, sticky='nsew', padx=(0, 5) if col == 0 else (5, 0))
            cards.columnconfigure(col, weight=1, uniform='pz')
            tk.Label(card, text=label, bg=white, fg=muted, font=('Segoe UI', 12)).pack(anchor='w')
            value = tk.Label(card, textvariable=self.pz_values[key], bg=white, fg='#153f58', font=('Segoe UI', 36, 'bold'))
            value.pack(anchor='w')
            self.value_labels[key] = value
        self.diff_card = tk.Frame(side, bg='#e8f2ee', padx=18, pady=12, highlightbackground='#cadfd4', highlightthickness=1)
        self.diff_card.pack(fill='x', pady=(10, 14))
        diff_text = tk.Frame(self.diff_card, bg='#e8f2ee')
        diff_text.pack(side='left', fill='y')
        tk.Label(diff_text, text='中心 Difference', bg='#e8f2ee', fg='#385e50', font=('Segoe UI', 14, 'bold')).pack(anchor='w')
        self.good_label = tk.Label(diff_text, textvariable=self.algorithm_label, bg='#e8f2ee', fg='#176135', font=('Microsoft YaHei', 9))
        self.good_label.pack(anchor='w', pady=(7, 0))
        tk.Label(diff_text,textvariable=self.overlap_label,bg='#e8f2ee',fg='#385e50',font=('Microsoft YaHei',9)).pack(anchor='w',pady=(4,0))
        self.value_labels['difference'] = tk.Label(self.diff_card, textvariable=self.pz_values['difference'], bg='#e8f2ee', fg='#176135', font=('Segoe UI', 39, 'bold'))
        self.value_labels['difference'].pack(side='right')

        fits = ttk.Frame(side, style='Panel.TFrame', padding=(14, 12))
        fits.pack(fill='x')
        ttk.Label(fits, text='拟合参数', style='Panel.TLabel', font=('Microsoft YaHei', 10, 'bold')).pack(anchor='w', pady=(0, 10))
        grid = ttk.Frame(fits, style='Panel.TFrame')
        grid.pack(fill='x')
        for col, title in enumerate(['中心 ±0.1 V', 'G (nS)', 'log₁₀(G/nS)', 'R²']):
            ttk.Label(grid, text=title, style='Panel.TLabel', foreground=muted, font=('Microsoft YaHei', 8)).grid(row=0, column=col, sticky='w', padx=(0, 4))
        for row, (title, key) in enumerate([('升扫', 'up'), ('降扫', 'down')], 1):
            ttk.Label(grid, text=title, style='Panel.TLabel', font=('Microsoft YaHei', 9)).grid(row=row, column=0, sticky='w', pady=7, padx=(0, 8))
            for col, suffix in enumerate(['slope', 'log', 'r2'], 1):
                ttk.Label(grid, textvariable=self.metrics[key+'_'+suffix], style='Panel.TLabel', font=('Consolas', 9)).grid(row=row, column=col, sticky='w', padx=(0, 4))

        ttk.Label(side,textvariable=self.straight_label,wraplength=325,font=('Microsoft YaHei',9)).pack(fill='x',pady=6)
        manual = ttk.Frame(sidebar, style='Panel.TFrame', padding=(14, 10))
        manual.pack(side='bottom', fill='x',before=scrollarea)
        self.indicator = tk.Canvas(manual, height=34, bg=white, highlightthickness=0)
        self.indicator.pack(fill='x')
        self.indicator.bind('<Button-1>', lambda event: self.guard(self.toggle))
        actions = ttk.Frame(manual, style='Panel.TFrame')
        actions.pack(fill='x', pady=(4, 10))
        self.save = ttk.Button(actions, text='保留  G', style='Primary.TButton', command=lambda: self.guard(lambda: self.mark(True)))
        self.save.pack(side='left', fill='x', expand=True, padx=(0, 6))
        self.unsave = ttk.Button(actions, text='取消  U', command=lambda: self.guard(lambda: self.mark(False)))
        self.unsave.pack(side='left', fill='x', expand=True)
        counts = ttk.Frame(manual, style='Panel.TFrame')
        counts.pack(fill='x')
        for text, var in [('已保留  ', self.count), ('    占比  ', self.yield_var)]:
            ttk.Label(counts, text=text, style='Panel.TLabel', foreground=muted, font=('Microsoft YaHei', 9)).pack(side='left')
            ttk.Label(counts, textvariable=var, style='Panel.TLabel', font=('Segoe UI', 11, 'bold')).pack(side='left')
        self.detail = tk.StringVar()

        chart = ttk.Frame(body, style='Panel.TFrame', padding=(12, 10))
        chart.pack(side='left', fill='both', expand=True)
        plothead = ttk.Frame(chart, style='Panel.TFrame')
        plothead.pack(fill='x', padx=8, pady=(0, 4))
        ttk.Label(plothead, text='I–V 曲线', style='Panel.TLabel', font=('Microsoft YaHei', 12, 'bold')).pack(side='left')
        ttk.Label(plothead, text='原始信号', style='Panel.TLabel', foreground=muted, font=('Microsoft YaHei', 9)).pack(side='right')
        warning_controls = ttk.Frame(chart, style='Panel.TFrame')
        warning_controls.pack(fill='x', padx=8, pady=(0, 4))
        self.warning_toggle = ttk.Checkbutton(warning_controls, text='添加警示线', variable=self.warning_enabled,
                                               command=self.update_warning_lines)
        self.warning_toggle.pack(side='left')
        ttk.Label(warning_controls, text='电流 (nA)', style='Panel.TLabel').pack(side='left', padx=(8, 4))
        self.warning_entry = ttk.Entry(warning_controls, textvariable=self.warning_current, width=10)
        self.warning_entry.pack(side='left', padx=(0, 8))
        self.warning_pair_toggle = ttk.Checkbutton(warning_controls, text='± 成对', variable=self.warning_pair,
                                                    command=self.update_warning_lines)
        self.warning_pair_toggle.pack(side='left', padx=(0, 8))
        self.warning_apply = ttk.Button(warning_controls, text='应用', style='Small.TButton',
                                        command=self.apply_warning_current)
        self.warning_apply.pack(side='left')
        self.figure = Figure(figsize=(8, 5), dpi=100, layout='constrained', facecolor=white)
        self.ax = self.figure.add_subplot()
        self.canvas = FigureCanvasTkAgg(self.figure, master=chart)
        widget = self.canvas.get_tk_widget()
        widget.bind('<Map>', lambda event: widget.after_idle(lambda: widget.event_generate(
            '<Configure>', width=widget.winfo_width(), height=widget.winfo_height())), add='+')
        self.toolbar = NavigationToolbar2Tk(self.canvas, chart, pack_toolbar=False)
        controls = ttk.Frame(chart, style='Panel.TFrame')
        controls.pack(side='bottom', fill='x', padx=8, pady=(8, 0))
        self.reset_button = ttk.Button(controls, text='复位', style='Small.TButton', command=self.reset_view)
        self.reset_button.pack(side='left', padx=(0, 6))
        for label, callback in [('平移', self.toolbar.pan), ('缩放', self.toolbar.zoom), ('保存图片', self.toolbar.save_figure)]:
            ttk.Button(controls, text=label, style='Small.TButton', command=callback).pack(side='left', padx=(0, 6))
        widget.pack(fill='both', expand=True)
        for key, step in [('Up', -1), ('Left', -1), ('Down', 1), ('Right', 1)]:
            self.bind('<' + key + '>', lambda event, delta=step: self.shortcut(event, lambda: self.move(delta)))
        self.bind('<g>', lambda event: self.shortcut(event, lambda: self.mark(True)))
        self.bind('<G>', lambda event: self.shortcut(event, lambda: self.mark(True)))
        self.bind('<u>', lambda event: self.shortcut(event, lambda: self.mark(False)))
        self.bind('<U>', lambda event: self.shortcut(event, lambda: self.mark(False)))
        self.bind('<space>', lambda event: self.shortcut(event, self.toggle))
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.draw_empty('选择文件夹后显示当前 I–V 曲线')
        self.update_state()

    def guard(self, fn):
        try:
            return fn()
        except Exception as exc:
            self.status.set('操作失败：' + str(exc))
            messagebox.showerror('操作失败', str(exc), parent=self)

    def shortcut(self, event, fn):
        if isinstance(event.widget, (ttk.Entry, ttk.Combobox, tk.Entry)):
            return
        self.guard(fn)
        return 'break'

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self, title='选择 TDMS 数据文件夹', initialdir=self.folder or BASE.parent)
        if folder:
            self.open_folder(folder)

    def open_folder(self, folder):
        if self.scanning:
            raise ValueError('正在预筛，请完成后再切换文件夹。')
        files = list_files(folder)
        if not files:
            raise ValueError('所选目录没有 TDMS 文件（不递归子目录）。')
        # The background scan verifies every digest before it populates the Good view.
        good, stale = self.store.valid_marks(folder, files) if self.view_mode.get() == '全部' else ({}, [])
        last = self.store.position(folder)
        self.folder, self.files, self.good = Path(folder).resolve(), files, good
        self.all_files = files
        self.prefilter_records = {}
        self.directory.set(str(self.folder))
        self.total.set(str(len(files)))
        self.file_combo.configure(values=[p.name for p in files])
        index = next((i for i, p in enumerate(files) if p.name == last), 0)
        if self.view_mode.get() == '全部':
            self.show_file(index)
            self.filter_summary.set(f'全部 {len(files)} · 尚未预筛')
        else:
            self.filename.set(last or '')
            self.rescan()
        if stale:
            self.status.set(f'{len(stale)} 个历史 Good 文件缺失或内容已变，本次不计入 Good；请重新检查。')

    def show_file(self, index):
        if self.scanning: return
        if not self.files:
            return
        if not 0 <= index < len(self.files):
            raise ValueError('文件序号超出范围。')
        start = time.perf_counter()
        self.index, self.current = index, None
        path = self.files[index]
        self.filename.set(path.name)
        self.position_var.set(str(index + 1))
        self.clear_metrics()
        self.detail.set('正在读取；尚未确认通道单位。')
        self.draw_empty(path.name + ' · 正在读取')
        self.update_state()
        try:
            curve = read_curve(path)
        except Exception:
            self.draw_empty(path.name + ' · 读取失败（可继续切换其他文件）')
            raise
        self.current = curve
        record = self.prefilter_records.get(path.name)
        if self.prefilter_records:
            if record is None or record.get('sha256') != curve['sha256']:
                self.prefilter_records[path.name] = prefilter_record(curve)
                self.apply_view()
                self.status.set('文件内容已变，已重新计算预筛并更新列表。')
                return
        if path.name in self.good and self.good[path.name] != curve['sha256']:
            del self.good[path.name]
        self.store.position(self.folder, path.name)
        self.draw_empty('IV Curve · ' + path.name)
        self.ax.axvspan(-.1,.1,color='#257796',alpha=.07,label='电导分析窗')
        self.ax.plot(curve['x'], curve['y'], color='#287597', lw=.7)
        self.ax.set_xlabel('Sample Bias (' + (curve['x_unit'] or 'raw / 单位未声明') + ')')
        self.ax.set_ylabel('Current (' + (curve['y_unit'] or 'raw / 单位未声明') + ')')
        self.ax.margins(x=.025, y=.08)
        self.update_warning_lines()
        for direction, fit in curve['center_fits'].items():
            if fit:
                for suffix, key in [('slope', 'slope'), ('log', 'log10_slope'), ('r2', 'r2')]:
                    value=fit[key]
                    self.metrics[f'{direction}_{suffix}'].set('—' if value is None else f'{value:.6g}')
        if record is None:
            record = prefilter_record(curve)
        legacy = curve['legacy']
        fmt = lambda value: '—' if value is None else str(value)
        for key, variable in self.pz_values.items():
            variable.set(fmt(record['center_'+key] if key!='difference' else record['difference']))
        category=classify_record(record,**self.applied_straight)
        self.algorithm_label.set('中心预筛  '+{'pass':'通过','excluded':'排除','unknown':'待核查'}[category])
        self.overlap_label.set('中心重合差  '+('—' if record['overlap_percent'] is None else f'{record["overlap_percent"]:.2f}%'))
        color = '#176135' if category=='pass' else '#a74217' if category=='excluded' else '#394a5e'
        self.value_labels['difference'].configure(fg=color)
        self.good_label.configure(foreground=color)
        self.set_difference_background('#e8f2ee' if category=='pass' else '#fff1e7' if category=='excluded' else '#edf1f5')
        self.detail.set(f'{len(curve["x"]):,} 点 · {len(curve["branches"])} 个方向段\nBias：{curve["x_unit"] or "单位未声明"}；Current：{curve["y_unit"] or "单位未声明"}\n未换算、未平滑、未扣背景。')
        overlap=record['overlap_percent']
        center_slopes=[]
        for direction in ('up','down'):
            fit=curve['center_fits'].get(direction)
            center_slopes.append('未定义' if not fit else f'{fit["slope"]:.6g} nS')
        self.detail.set(self.detail.get()+f'\n中心 ±0.1 V：Difference {record["difference"] if record["difference"] is not None else "—"}'
                        +('；重合差 —' if overlap is None else f'；重合差 {overlap:.2f}%')
                        +f'\n中心斜率：升 {center_slopes[0]}；降 {center_slopes[1]}。'
                        +f'\n原版固定索引 PZ {legacy["pz_up"] if legacy["pz_up"] is not None else "—"}/{legacy["pz_down"] if legacy["pz_down"] is not None else "—"}；Difference {legacy["difference"] if legacy["difference"] is not None else "—"}，仅供对照。')
        lines=['中心 ±0.1 V · R² / 弯曲偏离（可选）']
        for d,label in [('up','升扫'),('down','降扫')]:
            m=record['straightness'][d]
            lines.append(label+('：无法计算' if m is None else f'：{m["r2"]:.5f} / {m["bend_percent"]:.2f}%'))
        lines.append({'pass':'预筛通过','excluded':'预筛排除','unknown':'待核查'}[category])
        self.straight_label.set('\n'.join(lines))
        self.update_state()
        self.toolbar.update()
        self.canvas.draw_idle()
        self.status.set(f'{path.name}  ·  {len(curve["x"]):,} 点  ·  {time.perf_counter() - start:.3f} s')
        if not legacy['supported']:
            self.status.set('当前采样结构不符合已验证的原版 80,000 点三角扫描，旧版参数不计算；仍可浏览并人工保留。')

    def reset_view(self):
        self.toolbar.home()
        self.update_warning_lines()

    def apply_warning_current(self):
        try:
            value = float(self.warning_current.get())
        except (TypeError, ValueError):
            self.status.set('警示线电流必须是有限数值。')
            return
        if not math.isfinite(value):
            self.status.set('警示线电流必须是有限数值。')
            return
        self.applied_warning_current = value
        self.update_warning_lines()

    def update_warning_lines(self):
        for artist in self.warning_artists:
            artist.remove()
        self.warning_artists.clear()
        if self.current is not None and self.warning_enabled.get():
            value = self.applied_warning_current
            levels = [value] if not self.warning_pair.get() or value == 0 else [-abs(value), abs(value)]
            self.warning_artists = [self.ax.axhline(level, color='#bd5b48', linestyle='--', linewidth=1)
                                    for level in levels]
        if self.current is not None:
            self.ax.relim()
            self.ax.autoscale(enable=True, axis='y')
        self.canvas.draw_idle()

    def draw_empty(self, title):
        self.ax.clear()
        self.warning_artists.clear()
        self.ax.set_facecolor('#ffffff')
        self.ax.set_title(title, loc='left', fontsize=10, color='#627480', pad=12)
        self.ax.spines[['top', 'right']].set_visible(False)
        for edge in ('left', 'bottom'):
            self.ax.spines[edge].set_color('#d6e0e7')
        self.ax.tick_params(colors='#576e7c', labelsize=9, length=0, pad=7)
        self.ax.minorticks_off()
        self.ax.grid(which='major', color='#e4ebf0', linewidth=.7)
        self.canvas.draw_idle()

    def clear_metrics(self):
        self.straight_label.set('中心 ±0.1 V：—')
        for var in self.metrics.values():
            var.set('—')
        for variable in self.pz_values.values():
            variable.set('—')
        self.algorithm_label.set('中心预筛  —')
        self.overlap_label.set('中心重合差  —')
        self.value_labels['difference'].configure(fg='#394a5e')
        self.good_label.configure(foreground='#394a5e')
        self.set_difference_background('#edf1f5')

    def set_difference_background(self, color):
        self.diff_card.configure(background=color)
        for widget in self.diff_card.winfo_children():
            widget.configure(background=color)
            for child in widget.winfo_children():
                child.configure(background=color)

    def update_state(self):
        usable = self.current is not None and not self.scanning
        saved = usable and self.files[self.index].name in self.good
        visible_good = sum(p.name in self.good for p in self.files)
        self.count.set(str(visible_good))
        self.yield_var.set(f'{100 * visible_good / len(self.files):.2f}%' if self.files else '0%')
        self.save.configure(state='normal' if usable else 'disabled')
        self.unsave.configure(state='normal' if usable else 'disabled')
        self.back.configure(state='normal' if not self.scanning and self.index > 0 else 'disabled')
        self.forward.configure(state='normal' if not self.scanning and self.files and self.index < len(self.files) - 1 else 'disabled')
        self.indicator.delete('all')
        self.indicator.create_oval(2, 10, 14, 22, fill='#28b846' if saved else '#b9beb9', outline='')
        self.indicator.create_text(24, 16, anchor='w', text='已保留 G' if saved else '未保留', fill='#195f2b' if saved else '#4d554f', font=('Microsoft YaHei', 10, 'bold'))

    def move(self, step):
        if self.scanning: return
        if self.files:
            target = max(0, min(len(self.files) - 1, self.index + step))
            if target != self.index:
                self.show_file(target)

    def jump(self):
        if self.scanning: return
        try:
            index = int(self.position_var.get()) - 1
            if not 0 <= index < len(self.files):
                raise ValueError()
        except ValueError:
            self.position_var.set(str(self.index + 1))
            raise ValueError(f'请输入 1–{len(self.files)} 的文件序号。') from None
        self.show_file(index)

    def mark(self, good):
        if self.current is None or self.scanning:
            return
        path = self.files[self.index]
        self.store.mark(self.folder, path, self.current['sha256'], good)
        if good:
            self.good[path.name] = self.current['sha256']
        else:
            self.good.pop(path.name, None)
        self.update_state()
        self.status.set(f'{path.name}：' + ('Good 已保存。' if good else '已取消 Good；历史导出副本不删除。'))

    def toggle(self):
        if self.current is not None:
            self.mark(self.files[self.index].name not in self.good)

    def choose_output(self):
        path = filedialog.askdirectory(parent=self, title='选择 Good 副本导出父目录', initialdir=BASE)
        if path:
            self.output.set(path)

    def export(self):
        if self.scanning: raise ValueError('请等待预筛完成。')
        if self.folder is None:
            raise ValueError('请先打开数据文件夹。')
        selected = {p.name:self.good[p.name] for p in self.files if p.name in self.good}
        out = export_good(self.folder, selected, self.output.get())
        (out / 'INCOMPLETE.txt').write_text('正在补充预筛来源信息。', encoding='utf-8')
        manifest_path = out / 'selection.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['prefilter'] = dict(view=self.view_mode.get(), rule='center-window Difference <= 3 AND overlap <= threshold; optional center-window R2/binned-residual thresholds, BOTH directions',
                                    bias_window_V=[-.1,.1], difference_max=3, log10_gap_enabled=False, straightness=self.applied_straight,
                                    overlap_definition='mean absolute up/down current difference across 20 matched Bias bins / (mean absolute fitted slope * 0.2 V) * 100',
                                    bend_definition='max abs mean OLS residual in 20 center-window Bias bins / abs(slope * Bias span) * 100; at least 5 points per bin',
                                    applied=bool(self.prefilter_records), folder_files=len(self.all_files), visible_files=len(self.files))
        manifest['prefilter']['selected_metrics']={name:self.prefilter_records.get(name) for name in selected}
        decisions={(name,digest):origin for name,digest,origin in self.store.db.execute(
            'SELECT name,sha256,origin FROM decisions WHERE folder=?',(self.store.folder_key(self.folder),))}
        for record in manifest['files']:
            record['selection_origin']=decisions.get((record['file'],record['sha256']),'legacy_manual')
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        (out / 'INCOMPLETE.txt').unlink()
        self.status.set(f'已复制当前视图中 {len(selected)} 个已保留文件：{out}')
        return out

    def rescan(self):
        if self.scanning or not self.all_files: return
        self.scanning = True
        self.prefilter_records = {}
        self.files = []
        self.index = -1
        self.total.set('0')
        self.position_var.set('0')
        self.current = None
        self.clear_metrics()
        self.draw_empty('预筛中…')
        self.update_state()
        self.view_combo.configure(state='disabled')
        self.file_combo.configure(state='disabled')
        self.rescan_button.configure(state='disabled')
        self.filter_summary.set('正在预筛…')
        self.scan_cancel.clear()
        files = list(self.all_files)
        def work():
            try:
                def progress(done,total):
                    if done % 25 == 0 or done == total:
                        self.scan_messages.put(('progress',(done,total)))
                records = scan_prefilter(files, self.scan_cancel, progress)
                self.scan_messages.put(('done',records))
            except Exception as exc: self.scan_messages.put(('error',str(exc)))
        self.scan_thread = threading.Thread(target=work,daemon=True,name='iv-prefilter')
        self.scan_thread.start()
        self.scan_job = self.after(50,self.poll_scan)

    def poll_scan(self):
        while True:
            try: kind,value = self.scan_messages.get_nowait()
            except queue.Empty: break
            if kind=='progress':
                self.filter_summary.set(f'预筛 {value[0]} / {value[1]}')
            else:
                self.scan_thread.join()
                self.scanning = False
                self.view_combo.configure(state='readonly')
                self.file_combo.configure(state='readonly')
                self.rescan_button.configure(state='normal')
                if kind=='done' and value is not None:
                    self.prefilter_records = value
                    self.guard(self.apply_view)
                else:
                    self.status.set('预筛失败：'+str(value))
                    self.filter_summary.set('预筛未完成，请重新预筛')
                self.scan_job = None
                return
        self.scan_job = self.after(50,self.poll_scan)

    def apply_thresholds(self):
        if self.scanning: raise ValueError('请等待预筛完成再应用阈值。')
        settings=dict(enabled=self.straight_enabled.get(),r2_min=float(self.r2_min.get()),bend_max=float(self.bend_max.get()),overlap_max=float(self.overlap_max.get()))
        validate_straightness(settings['r2_min'],settings['bend_max'],settings['overlap_max'])
        self.applied_straight=settings
        if self.folder: self.apply_view()

    def apply_view(self):
        if self.scanning: return
        if self.view_mode.get() != '全部' and not self.prefilter_records:
            self.rescan(); return
        previous = (self.filename.get() or self.store.position(self.folder)) if self.folder else ''
        mode = self.view_mode.get()
        for record in self.prefilter_records.values():
            record['category']=classify_record(record,**self.applied_straight)
        if self.folder and self.prefilter_records:
            saved=self.store.default_keep(self.folder,self.prefilter_records)
            self.good={name:digest for name,digest in saved.items()
                       if self.prefilter_records.get(name,{}).get('sha256')==digest}
        category = {'预筛通过':'pass','已排除':'excluded','待核查':'unknown'}.get(mode)
        self.files = [p for p in self.all_files if category is None or self.prefilter_records.get(p.name,{}).get('category') == category]
        counts = {key:sum(r['category']==key for r in self.prefilter_records.values()) for key in ('pass','excluded','unknown')}
        visible = {p.name for p in self.files}
        hidden = sum(name not in visible for name in self.good)
        self.filter_summary.set(f'中心 ±0.1 V · Diff≤3 · 重合差≤{self.applied_straight["overlap_max"]:g}% · 直线度'+('开' if self.applied_straight['enabled'] else '关')+f' · 通过 {counts["pass"]} · 排除 {counts["excluded"]} · 待核查 {counts["unknown"]}'
                                + (f' · 隐藏历史保留 {hidden}' if hidden else ''))
        self.total.set(str(len(self.files)))
        self.file_combo.configure(values=[p.name for p in self.files])
        self.index = -1; self.current = None
        if self.files:
            index = next((i for i,p in enumerate(self.files) if p.name==previous),0)
            self.show_file(index)
        else:
            self.filename.set(''); self.position_var.set('0')
            self.clear_metrics(); self.draw_empty('当前视图没有文件'); self.update_state()
        if counts['unknown']:
            self.status.set(f'{counts["unknown"]} 个文件无法计算预筛指标；可切换“待核查”复查。')

    def close(self):
        self.scan_cancel.set()
        if self.scan_job:
            self.after_cancel(self.scan_job)
        self.store.close()
        self.destroy()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Independent IV Sweep viewer; manual Good selection only.')
    parser.add_argument('folder', nargs='?', help='Optional TDMS folder to open')
    args = parser.parse_args()
    app = Viewer()
    if args.folder:
        app.after(100, lambda: app.guard(lambda: app.open_folder(args.folder)))
    app.mainloop()
