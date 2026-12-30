# -*- coding: utf-8 -*-
"""
Simple desktop UI for the collage maker.
"""

import os
import queue
import random
import sys
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageTk

from collage_maker import layout_collage, load_image, render_collage, split_evenly

IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif')
THUMBNAIL_SIZE = (800, 800)
PRINT_LONG_SIDE = 5000  # pixels, over 400 dpi on Letter or A4 paper
CAN_PRINT = sys.platform == 'win32'
ACCENT = '#4a9eff'
CANVAS_COLOR = '#e4e4e7'
HINT = 'Click a photo to select it. Drag it onto another to swap them.'


class Photo:
    """An image file, with a small copy kept in memory for the preview."""

    def __init__(self, path):
        self.path = path
        self.turns = 0  # number of clockwise quarter turns
        image = load_image(path)
        self.size = image.size
        image.thumbnail(THUMBNAIL_SIZE)
        self.thumbnail = image

    def rotate(self):
        self.turns = (self.turns + 1) % 4
        self.size = self.size[::-1]
        self.thumbnail = self.thumbnail.transpose(Image.Transpose.ROTATE_270)


def load_full(path, turns):
    image = load_image(path)
    return image.rotate(-90 * turns, expand=True) if turns else image


def scale_layout(boxes, width, height, scale):
    """The (width, height) and boxes of a layout at another scale."""
    scaled = []
    for box in boxes:
        left, top, right, bottom = (round(value * scale) for value in box)
        scaled.append((left, top, max(left + 1, right), max(top + 1, bottom)))
    return (max(1, round(width * scale)), max(1, round(height * scale))), scaled


def output_paths(path, count):
    """`path` itself for one collage, or numbered variants of it for several."""
    if count == 1:
        return [path]
    base, ext = os.path.splitext(path)
    return [f'{base}_{i + 1}{ext}' for i in range(count)]


class CollageApp:
    def __init__(self, root):
        self.root = root
        self.photos = []
        self.selected = None
        self.drop_target = None
        self.page = 0
        self.background = '#ffffff'
        self.boxes = []         # (photo, box in canvas coordinates) for the visible page
        self.preview = None     # keeps a reference, otherwise Tk drops the image
        self.redraw_job = None
        self.loading = 0        # number of files still being loaded
        self.failed = []
        self.busy = ''          # what is going on, while saving or printing
        self.results = queue.Queue()  # callables passed from worker threads to the UI thread

        self.width = tk.StringVar(value='2400')
        self.photo_size = tk.DoubleVar(value=25)  # row height, % of the collage width
        self.spacing = tk.DoubleVar(value=0.5)    # % of the collage width
        self.count = tk.StringVar(value='1')
        self.status = tk.StringVar()

        root.title('Collage Maker')
        root.minsize(760, 560)
        self.build_ui()
        for variable in (self.width, self.photo_size, self.spacing, self.count):
            variable.trace_add('write', lambda *_: self.refresh())
        root.bind('<Control-o>', lambda _: self.add_files())
        root.bind('<Control-s>', lambda _: self.save())
        root.bind('<Control-p>', lambda _: self.print())
        self.refresh()
        self.poll_results()

    # ---- layout of the window ----

    def build_ui(self):
        side = ttk.Frame(self.root, padding=16)
        side.pack(side='left', fill='y')

        def button(text, command, parent=side):
            widget = ttk.Button(parent, text=text, command=command)
            widget.pack(fill='x', pady=2)
            return widget

        def label(text):
            ttk.Label(side, text=text).pack(anchor='w', pady=(10, 2))

        button('Add photos…', self.add_files)
        button('Add folder…', self.add_folder)

        label('Photo size')
        ttk.Scale(side, from_=6, to=60, variable=self.photo_size).pack(fill='x')
        label('Spacing')
        ttk.Scale(side, from_=0, to=4, variable=self.spacing).pack(fill='x')
        label('Background')
        self.color_button = tk.Button(side, bg=self.background, activebackground=self.background,
                                      relief='solid', borderwidth=1, command=self.pick_color)
        self.color_button.pack(fill='x')
        label('Image width (pixels)')
        ttk.Combobox(side, textvariable=self.width, width=18,
                     values=('1080', '1920', '2400', '3840', '6000')).pack(fill='x')
        label('Split into how many collages')
        ttk.Spinbox(side, textvariable=self.count, from_=1, to=99, width=18).pack(fill='x')

        ttk.Separator(side).pack(fill='x', pady=14)
        self.shuffle_button = button('Shuffle', self.shuffle)
        self.rotate_button = button('Rotate selected', self.rotate_selected)
        self.remove_button = button('Remove selected', self.remove_selected)
        self.clear_button = button('Clear all', self.clear)

        self.save_button = ttk.Button(side, text='Save collage…', command=self.save)
        self.save_button.pack(side='bottom', fill='x', ipady=6)
        self.print_button = ttk.Button(side, text='Print…', command=self.print)
        if CAN_PRINT:
            self.print_button.pack(side='bottom', fill='x', ipady=6, pady=(0, 4))

        main = ttk.Frame(self.root)
        main.pack(side='left', fill='both', expand=True)
        footer = ttk.Frame(main, padding=(10, 6))
        footer.pack(side='bottom', fill='x')
        ttk.Label(footer, textvariable=self.status).pack(side='left')
        self.pager = ttk.Frame(footer)
        ttk.Button(self.pager, text='‹', width=3, command=lambda: self.turn_page(-1)).pack(side='left')
        self.page_label = ttk.Label(self.pager, padding=(8, 0))
        self.page_label.pack(side='left')
        ttk.Button(self.pager, text='›', width=3, command=lambda: self.turn_page(1)).pack(side='left')

        self.canvas = tk.Canvas(main, bg=CANVAS_COLOR, highlightthickness=0, width=820, height=640)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda _: self.refresh())
        self.canvas.bind('<Button-1>', self.on_press)
        self.canvas.bind('<B1-Motion>', self.on_drag)
        self.canvas.bind('<ButtonRelease-1>', self.on_release)
        # bound to the canvas so that Delete still edits text in the input fields
        self.canvas.bind('<Delete>', lambda _: self.remove_selected())

    # ---- settings ----

    def get_width(self):
        """The collage width, or None while the field holds something unusable."""
        try:
            width = int(self.width.get())
        except ValueError:
            return None
        return width if 100 <= width <= 20000 else None

    def get_pages(self):
        try:
            count = int(self.count.get())
        except ValueError:
            count = 1
        return split_evenly(self.photos, count)

    def get_layout(self, photos, width):
        spacing = round(width * self.spacing.get() / 100)
        row_height = max(1, round(width * self.photo_size.get() / 100))
        return layout_collage([photo.size for photo in photos], width, row_height, spacing, spacing)

    def pick_color(self):
        color = colorchooser.askcolor(self.background, title='Background color')[1]
        if color:
            self.background = color
            self.color_button.configure(bg=color, activebackground=color)
            self.refresh()

    # ---- adding photos ----

    def add_files(self):
        pattern = ' '.join('*' + ext for ext in IMAGE_EXTENSIONS)
        self.add_paths(filedialog.askopenfilenames(
            title='Add photos', filetypes=[('Images', pattern), ('All files', '*.*')]))

    def add_folder(self):
        folder = filedialog.askdirectory(title='Add all photos in a folder')
        if not folder:
            return
        try:
            names = sorted(os.listdir(folder), key=str.lower)
        except OSError as error:
            messagebox.showerror('Collage Maker', f'Could not open the folder:\n{error}')
            return
        paths = [os.path.join(folder, name) for name in names
                 if name.lower().endswith(IMAGE_EXTENSIONS)]
        if paths:
            self.add_paths(paths)
        else:
            messagebox.showinfo('Collage Maker', 'There are no photos in that folder.')

    def add_paths(self, paths):
        paths = list(paths)
        if not paths:
            return
        self.loading += len(paths)
        self.refresh()

        def work():
            for path in paths:
                try:
                    photo = Photo(path)
                except Exception:  # damaged files can raise almost anything
                    photo = None
                self.results.put(lambda path=path, photo=photo: self.on_loaded(path, photo))

        threading.Thread(target=work, daemon=True).start()

    def on_loaded(self, path, photo):
        self.loading -= 1
        if photo:
            self.photos.append(photo)
        else:
            self.failed.append(os.path.basename(path))
        self.refresh()
        if not self.loading and self.failed:
            failed, self.failed = self.failed, []
            names = '\n'.join(failed[:10]) + ('\n…' if len(failed) > 10 else '')
            messagebox.showwarning('Collage Maker', f'Could not read {len(failed)} file(s):\n\n{names}')

    def poll_results(self):
        # reschedule first, as a callback may open a dialog and block for a while
        self.root.after(50, self.poll_results)
        while True:
            try:
                callback = self.results.get_nowait()
            except queue.Empty:
                return
            callback()

    # ---- editing ----

    def shuffle(self):
        random.shuffle(self.photos)
        self.refresh()

    def rotate_selected(self):
        if self.selected:
            self.selected.rotate()
            self.refresh()

    def remove_selected(self):
        if self.selected:
            self.photos.remove(self.selected)
            self.selected = None
            self.refresh()

    def clear(self):
        if messagebox.askyesno('Collage Maker', 'Remove all photos from the collage?\n'
                                                'The files themselves are not deleted.'):
            self.photos.clear()
            self.selected = None
            self.refresh()

    def turn_page(self, step):
        self.page = (self.page + step) % len(self.get_pages())
        self.selected = None
        self.refresh()

    def photo_at(self, x, y):
        for photo, (left, top, right, bottom) in self.boxes:
            if left <= x < right and top <= y < bottom:
                return photo
        return None

    def on_press(self, event):
        self.canvas.focus_set()
        if not self.photos:
            self.add_files()
            return
        self.selected = self.photo_at(event.x, event.y)
        self.draw_outlines()
        self.update_controls()

    def on_drag(self, event):
        if self.selected:
            target = self.photo_at(event.x, event.y)
            self.drop_target = target if target is not self.selected else None
            self.canvas.configure(cursor='fleur')
            self.draw_outlines()

    def on_release(self, _event):
        self.canvas.configure(cursor='')
        target, self.drop_target = self.drop_target, None
        if self.selected in self.photos and target in self.photos:
            a, b = self.photos.index(self.selected), self.photos.index(target)
            self.photos[a], self.photos[b] = self.photos[b], self.photos[a]
            self.refresh()

    # ---- preview ----

    def refresh(self):
        """Redraw soon; quick successive calls (dragging a slider) are merged into one."""
        if self.redraw_job is None:
            self.redraw_job = self.root.after(30, self.redraw)

    def redraw(self):
        self.redraw_job = None
        self.canvas.delete('all')
        self.boxes = []
        pages = self.get_pages()
        self.page = min(self.page, len(pages) - 1)
        photos = pages[self.page]
        view_width, view_height = self.canvas.winfo_width(), self.canvas.winfo_height()
        width = self.get_width()

        message = ''
        if not photos:
            if not self.loading:
                self.canvas.create_text(view_width / 2, view_height / 2, fill='#71717a',
                                        font=('Segoe UI', 14), text='Click here to add photos')
        elif width is None:
            message = 'Image width must be a number from 100 to 20000.'
        else:
            try:
                height, boxes = self.get_layout(photos, width)
            except ValueError:
                message = 'Too many photos for this width. Try less spacing or a larger width.'
            else:
                self.draw_preview(photos, boxes, width, height, view_width, view_height)
                message = f'{len(self.photos)} photos  ·  {width} × {height} px  ·  {HINT}'

        if self.busy:
            message = self.busy
        elif self.loading:
            message = f'Loading {self.loading} photos…'
        self.status.set(message)
        if len(pages) > 1:
            self.page_label.configure(text=f'Collage {self.page + 1} of {len(pages)}')
            self.pager.pack(side='right')
        else:
            self.pager.pack_forget()
        self.update_controls()

    def draw_preview(self, photos, boxes, width, height, view_width, view_height):
        scale = min((view_width - 40) / width, (view_height - 40) / height, 1)
        size, small_boxes = scale_layout(boxes, width, height, scale)
        image = render_collage((photo.thumbnail for photo in photos), small_boxes, size, self.background)
        self.preview = ImageTk.PhotoImage(image)
        dx, dy = (view_width - size[0]) // 2, (view_height - size[1]) // 2
        self.canvas.create_image(dx, dy, image=self.preview, anchor='nw')
        self.boxes = [(photo, (left + dx, top + dy, right + dx, bottom + dy))
                      for photo, (left, top, right, bottom) in zip(photos, small_boxes)]
        self.draw_outlines()

    def draw_outlines(self):
        self.canvas.delete('outline')
        for photo, box in self.boxes:
            if photo is self.selected or photo is self.drop_target:
                self.canvas.create_rectangle(*box, outline=ACCENT, width=4, tags='outline',
                                             dash=(6, 4) if photo is self.drop_target else ())

    def update_controls(self):
        def enable(widget, enabled):
            widget.state(['!disabled' if enabled else 'disabled'])

        enable(self.shuffle_button, len(self.photos) > 1)
        enable(self.clear_button, self.photos)
        enable(self.rotate_button, self.selected)
        enable(self.remove_button, self.selected)
        enable(self.save_button, self.can_export())
        enable(self.print_button, self.can_export())

    # ---- saving and printing ----

    def can_export(self):
        return bool(self.photos and self.get_width() and not self.loading and not self.busy)

    def get_jobs(self):
        """
        Everything a worker thread needs to draw each collage, so editing can go on meanwhile:
        a list of (sources, height, boxes), or None if there is no valid layout.
        """
        width = self.get_width()
        try:
            return [([(photo.path, photo.turns) for photo in photos], *self.get_layout(photos, width))
                    for photos in self.get_pages()]
        except ValueError as error:
            messagebox.showerror('Collage Maker', str(error))
            return None

    def print(self):
        if not CAN_PRINT or not self.can_export():
            return
        jobs = self.get_jobs()
        if not jobs:
            return
        width, background = self.get_width(), self.background
        owner = int(self.root.wm_frame(), 16)
        self.busy = 'Printing…'
        self.refresh()

        def render_pages():
            for sources, height, boxes in jobs:
                # draw at print resolution, whatever the width chosen for saving
                scale = PRINT_LONG_SIDE / max(width, height)
                size, page_boxes = scale_layout(boxes, width, height, scale)
                yield render_collage((load_full(*source) for source in sources), page_boxes, size, background)

        def work():
            error = None
            try:
                from printing import print_with_dialog  # Windows only
                print_with_dialog(owner, render_pages(), 'Collage')
            except Exception as exc:  # report any failure instead of dying silently
                error = exc
            self.results.put(lambda: self.on_printed(error))

        threading.Thread(target=work).start()

    def on_printed(self, error):
        self.busy = ''
        self.refresh()
        if error:
            messagebox.showerror('Collage Maker', f'Could not print the collage:\n{error}')

    def save(self):
        if not self.can_export():
            return
        jobs = self.get_jobs()
        if not jobs:
            return
        path = filedialog.asksaveasfilename(
            title='Save collage', initialfile='collage.jpg', defaultextension='.jpg',
            filetypes=[('JPEG image', '*.jpg'), ('PNG image', '*.png')])
        if not path:
            return
        paths = output_paths(path, len(jobs))
        # the save dialog only asked about `path`, not about the numbered names
        existing = [os.path.basename(p) for p in paths if p != path and os.path.exists(p)]
        if existing and not messagebox.askyesno(
                'Collage Maker', 'Replace these existing files?\n\n' + '\n'.join(existing[:10])
                + ('\n…' if len(existing) > 10 else '')):
            return
        width, background = self.get_width(), self.background
        self.busy = 'Saving…'
        self.refresh()

        def work():
            error = None
            try:
                for output, (sources, height, boxes) in zip(paths, jobs):
                    images = (load_full(*source) for source in sources)
                    image = render_collage(images, boxes, (width, height), background)
                    options = {'quality': 93} if output.lower().endswith(('.jpg', '.jpeg')) else {}
                    image.save(output, **options)
            except Exception as exc:  # report any failure instead of dying silently
                error = exc
            self.results.put(lambda: self.on_saved(paths, error))

        # not a daemon, so closing the window does not leave a half written file
        threading.Thread(target=work).start()

    def on_saved(self, paths, error):
        self.busy = ''
        self.refresh()
        if error:
            messagebox.showerror('Collage Maker', f'Could not save the collage:\n{error}')
        else:
            messagebox.showinfo('Collage Maker', 'Saved:\n\n' + '\n'.join(paths[:10])
                                + ('\n…' if len(paths) > 10 else ''))


def main():
    if sys.platform == 'win32':
        # draw sharply on high-DPI screens
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    CollageApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
