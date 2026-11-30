#!/usr/bin/python3
import os
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk

from folder_operations import (
    directory_snapshot,
    display_text,
    export_csv,
    merge_directory,
    move_directory,
    scan_directories,
    trash_directory,
    validate_sources,
    validate_target,
)


__version__ = "0.1.2"


def send_to_trash(path):
    if not Gio.File.new_for_path(path).trash(None):
        raise OSError("La papelera no está disponible para esta ruta.")


class App(Gtk.Window):
    def __init__(self):
        super().__init__(title="Duplicate Folder Finder")
        self.set_default_size(1050, 650)
        self.connect("delete-event", self.on_close)
        self.connect("destroy", Gtk.main_quit)
        self.roots = Gtk.ListStore(str, object)
        self.results = Gtk.TreeStore(str, str, object)
        self.stop = threading.Event()
        self.job = None
        self.pulse_id = 0
        self.idle_buttons = []

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        layout.set_border_width(10)
        self.add(layout)
        toolbar = Gtk.Box(spacing=6)
        layout.pack_start(toolbar, False, False, 0)
        self.add_button(toolbar, "Agregar raíz", self.add_root)
        self.add_button(toolbar, "Quitar raíz", self.remove_root)
        self.ignore_case = Gtk.CheckButton(label="Ignorar mayúsculas")
        toolbar.pack_start(self.ignore_case, False, False, 0)
        self.idle_buttons.append(self.ignore_case)
        self.add_button(toolbar, "Buscar", self.scan)
        self.cancel_button = Gtk.Button(label="Cancelar")
        self.cancel_button.connect("clicked", self.cancel_scan)
        self.cancel_button.set_sensitive(False)
        toolbar.pack_start(self.cancel_button, False, False, 0)

        self.roots_view = Gtk.TreeView(model=self.roots)
        self.roots_view.append_column(
            Gtk.TreeViewColumn("Directorios raíz", Gtk.CellRendererText(), text=0)
        )
        roots_scroll = Gtk.ScrolledWindow()
        roots_scroll.set_min_content_height(100)
        roots_scroll.add(self.roots_view)
        layout.pack_start(roots_scroll, False, True, 0)

        self.tree = Gtk.TreeView(model=self.results)
        self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        for index, label in enumerate(("Nombre", "Ruta completa")):
            column = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=index)
            column.set_resizable(True)
            self.tree.append_column(column)
        results_scroll = Gtk.ScrolledWindow()
        results_scroll.add(self.tree)
        layout.pack_start(results_scroll, True, True, 0)

        actions = Gtk.Box(spacing=6)
        layout.pack_start(actions, False, False, 0)
        for label, handler in (
            ("Abrir", self.open_folders),
            ("Mover", self.move),
            ("Enviar a papelera", self.trash),
            ("Fusionar", self.merge),
            ("Exportar CSV", self.export),
        ):
            self.add_button(actions, label, handler)

        self.status = Gtk.Label(label="Agregue directorios raíz.")
        layout.pack_start(self.status, False, False, 0)
        self.progress = Gtk.ProgressBar()
        layout.pack_start(self.progress, False, False, 0)

    def add_button(self, box, label, handler):
        button = Gtk.Button(label=label)
        button.connect("clicked", handler)
        box.pack_start(button, False, False, 0)
        self.idle_buttons.append(button)

    def dialog(self, message, details=(), *, confirm=False):
        window = Gtk.MessageDialog(
            transient_for=self, modal=True, text=display_text(message),
            message_type=Gtk.MessageType.QUESTION if confirm else Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.YES_NO if confirm else Gtk.ButtonsType.OK,
        )
        if confirm:
            window.set_default_response(Gtk.ResponseType.NO)
        if details:
            view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
            view.get_buffer().set_text(display_text("\n".join(details)))
            scroll = Gtk.ScrolledWindow()
            scroll.set_min_content_width(540)
            scroll.set_min_content_height(120 if len(details) > 4 else 75)
            scroll.add(view)
            window.get_message_area().pack_start(scroll, True, True, 6)
            scroll.show_all()
        response = window.run()
        window.destroy()
        return response == Gtk.ResponseType.YES

    def choose(self, title, action=Gtk.FileChooserAction.SELECT_FOLDER):
        chooser = Gtk.FileChooserDialog(title=title, transient_for=self, action=action)
        chooser.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Aceptar", Gtk.ResponseType.OK)
        if action == Gtk.FileChooserAction.SAVE:
            chooser.set_do_overwrite_confirmation(True)
        path = chooser.get_filename() if chooser.run() == Gtk.ResponseType.OK else None
        chooser.destroy()
        return path

    def add_root(self, *_):
        path = self.choose("Seleccionar raíz")
        if path:
            path = os.path.realpath(path)
            if path not in self.root_paths():
                self.roots.append([display_text(path), path])

    def remove_root(self, *_):
        model, row = self.roots_view.get_selection().get_selected()
        if row is not None:
            model.remove(row)

    def root_paths(self):
        return [row[1] for row in self.roots]

    def on_close(self, *_):
        if self.job == "operation":
            return True
        self.stop.set()
        return False

    def start_job(self, job, message):
        self.job = job
        self.status.set_text(message)
        for button in self.idle_buttons:
            button.set_sensitive(False)
        self.cancel_button.set_sensitive(job == "scan")
        self.pulse_id = GLib.timeout_add(150, self.pulse)

    def finish_job(self):
        GLib.source_remove(self.pulse_id)
        self.pulse_id = 0
        self.job = None
        self.progress.set_fraction(0)
        for button in self.idle_buttons:
            button.set_sensitive(True)
        self.cancel_button.set_sensitive(False)

    def pulse(self):
        self.progress.pulse()
        return GLib.SOURCE_CONTINUE

    def scan(self, *_, outcome=""):
        roots = self.root_paths()
        if not roots:
            self.dialog("Agregue al menos una raíz.")
            return
        self.results.clear()
        self.stop.clear()
        self.start_job("scan", "Explorando el primer nivel…")
        threading.Thread(
            target=self.scan_worker, args=(roots, self.ignore_case.get_active(), outcome),
            daemon=True,
        ).start()

    def cancel_scan(self, *_):
        self.stop.set()
        self.cancel_button.set_sensitive(False)
        self.status.set_text("Cancelando búsqueda…")

    def scan_progress(self, count):
        if not self.stop.is_set():
            self.status.set_text(f"Explorando: {count} directorios")
        return GLib.SOURCE_REMOVE

    def scan_worker(self, roots, ignore_case, outcome):
        try:
            result = scan_directories(
                roots, ignore_case, self.stop,
                lambda count: GLib.idle_add(self.scan_progress, count),
            )
        except Exception as error:
            GLib.idle_add(self.scan_failed, str(error))
        else:
            GLib.idle_add(self.show_results, *result, outcome)

    def scan_failed(self, error):
        self.finish_job()
        self.status.set_text("Falló la búsqueda.")
        self.dialog("Falló la búsqueda.", [error])
        return GLib.SOURCE_REMOVE

    def show_results(self, groups, scanned, errors, outcome):
        count = 0
        for name, directories in sorted(groups.items()):
            if len(directories) < 2:
                continue
            count += 1
            group = self.results.append(
                None, [f"{display_text(name)} ({len(directories)})", "", None],
            )
            for directory in sorted(directories, key=lambda item: (item.name, item.path)):
                self.results.append(group, [
                    display_text(directory.name), display_text(directory.path), directory,
                ])
        self.tree.expand_all()
        self.finish_job()
        status = f"{count} grupos | {scanned} carpetas del primer nivel | {errors} errores de lectura"
        if self.stop.is_set() or errors:
            status += " | Búsqueda parcial"
        if outcome:
            status += f" | {outcome}"
        self.status.set_text(status)
        return GLib.SOURCE_REMOVE

    def selected(self):
        model, paths = self.tree.get_selection().get_selected_rows()
        selected = {}
        for path in paths:
            row = model[path]
            entries = (row,) if row[2] is not None else row.iterchildren()
            for child in entries:
                directory = child[2]
                selected[directory.path] = directory
        return [selected[path] for path in sorted(selected)]

    def open_folders(self, *_):
        errors = []
        for directory in self.selected():
            try:
                if directory_snapshot(directory.path).identity[:2] != directory.identity[:2]:
                    raise ValueError("La carpeta cambió. Volvé a buscar.")
                Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(directory.path).get_uri(), None)
            except (OSError, ValueError, GLib.Error) as error:
                errors.append(f"{directory.path}: {error}")
        if errors:
            self.dialog("Algunas carpetas no se pudieron abrir.", errors)

    def checked_sources(self):
        sources = self.selected()
        try:
            validate_sources(sources, self.root_paths())
        except (OSError, ValueError) as error:
            self.dialog("No se puede continuar con la selección.", [str(error)])
            return []
        return sources

    def trash(self, *_):
        sources = self.checked_sources()
        if sources and self.dialog(
            f"¿Enviar {len(sources)} carpetas a la papelera?",
            [source.path for source in sources], confirm=True,
        ):
            self.run_operation(
                sources, lambda source, _conflict: trash_directory(source, send_to_trash)
            )

    def choose_target(self, sources, *, merge):
        prompt = "Carpeta existente que recibirá el contenido" if merge else "Destino del movimiento"
        path = self.choose(prompt)
        if not path:
            return None, []
        try:
            target = directory_snapshot(os.path.realpath(path))
            if merge:
                sources = [source for source in sources if source.path != target.path]
            validate_target(sources, target, merge=merge)
        except (OSError, ValueError) as error:
            self.dialog("No se puede usar el destino elegido.", [str(error)])
            return None, []
        return target, sources

    def move(self, *_):
        sources = self.checked_sources()
        if not sources:
            return
        target, sources = self.choose_target(sources, merge=False)
        if target and self.dialog(
            "¿Mover las carpetas elegidas?",
            [f"Destino: {target.path}", *(source.path for source in sources)], confirm=True,
        ):
            self.run_operation(
                sources, lambda source, _conflict: move_directory(source, target, send_to_trash)
            )

    def merge(self, *_):
        sources = self.checked_sources()
        if not sources:
            return
        target, sources = self.choose_target(sources, merge=True)
        if sources and self.dialog(
            "¿Fusionar las carpetas elegidas?",
            [
                f"Destino: {target.path}",
                "Los conflictos quedan en el origen. Se retiran carpetas vacías.",
                *(source.path for source in sources),
            ],
            confirm=True,
        ):
            self.run_operation(
                sources, lambda source, conflict: merge_directory(source, target, send_to_trash, conflict)
            )

    def run_operation(self, sources, operation):
        self.start_job("operation", "Procesando carpetas…")
        threading.Thread(target=self.operation_worker, args=(sources, operation), daemon=True).start()

    def operation_worker(self, sources, operation):
        errors = []
        conflicts = []
        conflict_count = 0

        def remember_conflict(path):
            nonlocal conflict_count
            conflict_count += 1
            if len(conflicts) < 100:
                conflicts.append(path)

        for source in sources:
            try:
                operation(source, remember_conflict)
            except Exception as error:
                errors.append(f"{source.path}: {error}")
        GLib.idle_add(self.operation_done, errors, conflicts, conflict_count)

    def operation_done(self, errors, conflicts, conflict_count):
        self.finish_job()
        outcome = ""
        if errors or conflicts:
            if conflict_count > len(conflicts):
                conflicts.append(f"… y {conflict_count - len(conflicts)} más.")
            outcome = f"Operación: {len(errors)} errores, {conflict_count} conflictos"
            details = [*errors]
            if conflicts:
                details.extend(["Entradas que quedaron en el origen:", *conflicts])
            self.dialog(outcome, details)
        if self.root_paths():
            self.scan(outcome=outcome)
        return GLib.SOURCE_REMOVE

    def export(self, *_):
        path = self.choose("Exportar CSV", Gtk.FileChooserAction.SAVE)
        if not path:
            return
        parent, name = os.path.split(path)
        directories = (row[2] for group in self.results for row in group.iterchildren())
        try:
            export_csv(os.path.join(os.path.realpath(parent), name), directories)
        except (OSError, ValueError) as error:
            self.dialog("No se pudo exportar el CSV.", [str(error)])


if __name__ == "__main__":
    app = App()
    app.show_all()
    Gtk.main()
