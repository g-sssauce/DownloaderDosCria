import sys
import os

# Em .exe gerado com console=False (PyInstaller --windowed), sys.stdout e
# sys.stderr são None e o yt-dlp quebra ao tentar escrever neles.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import re
import shutil
import subprocess
import zipfile
import importlib.machinery
from pathlib import Path
from threading import Thread

import requests

APP_NAME = "DownloaderDosCria"
IS_FROZEN = getattr(sys, "frozen", False)
IS_WINDOWS = os.name == "nt"

# Pasta fixa de dados (FFmpeg, Deno, atualizações do yt-dlp)
if IS_WINDOWS and os.environ.get("LOCALAPPDATA"):
    DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / APP_NAME
else:
    DATA_DIR = Path.home() / f".{APP_NAME.lower()}"
YTDLP_DIR = DATA_DIR / "yt-dlp"
YTDLP_POINTER = YTDLP_DIR / "atual.txt"


# ---------------- yt-dlp atualizável ----------------
# O botão "Atualizar Sistema" baixa a versão nova do yt-dlp (arquivo .whl do PyPI)
# para YTDLP_DIR. Aqui, antes de importar o yt_dlp, mandamos o Python carregar
# essa versão baixada no lugar da que veio dentro do .exe.
class _WheelOverride:
    def __init__(self, wheels):
        self.wheels = wheels  # {"yt_dlp": "C:/.../yt_dlp-2026.12.6.whl", ...}

    def find_spec(self, name, path=None, target=None):
        top = name.partition(".")[0]
        if top not in self.wheels:
            return None
        search = [self.wheels[top]] if name == top else path
        return importlib.machinery.PathFinder.find_spec(name, search)


def _load_updated_ytdlp():
    try:
        names = YTDLP_POINTER.read_text(encoding="utf-8").split()
    except OSError:
        return None
    wheels = {}
    for n in names:
        p = YTDLP_DIR / n
        if not p.is_file():
            return None
        wheels[n.split("-")[0]] = str(p)
    if "yt_dlp" not in wheels:
        return None
    finder = _WheelOverride(wheels)
    sys.meta_path.insert(0, finder)
    return finder


_override = _load_updated_ytdlp()
try:
    import yt_dlp
except Exception:
    # versão baixada com problema: volta para a que veio no programa
    if _override:
        sys.meta_path.remove(_override)
        for m in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
            del sys.modules[m]
        YTDLP_POINTER.unlink(missing_ok=True)
    import yt_dlp

YTDLP_VERSION = yt_dlp.version.__version__


def _version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


def _cleanup_old_wheels():
    """Apaga versões antigas que não estão mais em uso."""
    try:
        keep = set(YTDLP_POINTER.read_text(encoding="utf-8").split())
    except OSError:
        keep = set()
    for f in YTDLP_DIR.glob("*.whl"):
        if f.name not in keep:
            try:
                f.unlink()
            except OSError:
                pass


from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QProgressBar,
    QFileDialog, QFrame, QButtonGroup
)

FFMPEG_EXE = "ffmpeg.exe" if IS_WINDOWS else "ffmpeg"
FFMPEG_DIR = DATA_DIR / "ffmpeg"
FFMPEG_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip",
]

# Deno: o yt-dlp precisa dele para resolver os desafios JavaScript do YouTube
DENO_EXE = "deno.exe" if IS_WINDOWS else "deno"
DENO_DIR = DATA_DIR / "deno"
DENO_URLS = [
    "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip",
]

PYPI_URL = "https://pypi.org/pypi/{}/json"

# preset -> (tipo, formato padrão)
PRESETS = {
    "🎹 Produção": ("audio", "WAV"),
    "📱 Referência": ("audio", "MP3"),
    "💽 Arquivo": ("audio", "FLAC"),
    "🎬 Vídeo": ("video", "MP4"),
}
FORMATOS = {
    "audio": ["MP3", "WAV", "FLAC"],
    "video": ["MP4", "MKV"],
}

NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0


def resource_path(rel):
    """Caminho de arquivos embutidos no .exe (ou ao lado do script)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel


def find_exe_in(folder, exe=None):
    exe = exe or FFMPEG_EXE
    folder = Path(folder)
    if not folder.exists():
        return None
    for root, _, files in os.walk(folder):
        if exe in files:
            return Path(root)
    return None


def find_ffmpeg_in(folder):
    return find_exe_in(folder, FFMPEG_EXE)


class Signals(QObject):
    """Ponte thread -> interface. Widgets só podem ser mexidos na thread principal."""
    status = pyqtSignal(str)
    progress = pyqtSignal(int)
    busy = pyqtSignal(bool)
    ffmpeg_ready = pyqtSignal(str)
    deno_ready = pyqtSignal(str)
    restart_needed = pyqtSignal()


class _QuietLogger:
    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        print(msg, file=sys.stderr)


class DownloaderApp(QWidget):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Downloader dos Cria")
        # abre quadrada e centralizada na tela
        self.resize(650, 300)
        tela = QApplication.primaryScreen().availableGeometry()
        self.move(tela.center() - self.rect().center())
        icon = resource_path("Downloads.ico")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))

        self.output_path = None
        self.current_preset = "audio"
        self.ffmpeg_path = None
        self.deno_path = None
        self.working = False

        self.signals = Signals()
        self.signals.status.connect(self.on_status)
        self.signals.progress.connect(self.on_progress)
        self.signals.busy.connect(self.on_busy)
        self.signals.ffmpeg_ready.connect(self.on_ffmpeg_ready)
        self.signals.deno_ready.connect(self.on_deno_ready)
        self.signals.restart_needed.connect(self.on_restart_needed)

        self.setStyleSheet(self.styles())
        self.init_ui()

        _cleanup_old_wheels()
        # ao abrir já prepara tudo e procura atualização do yt-dlp sozinho
        self.start_background(self.prepare_environment, update=True)

    # ---------------- UI ----------------
    def init_ui(self):
        main_layout = QHBoxLayout(self)
        content = QVBoxLayout()

        # INPUT
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Cole o link aqui...")
        self.url_input.returnPressed.connect(self.download)

        self.download_btn = QPushButton("⬇ Download")
        self.download_btn.clicked.connect(self.download)

        input_layout = QHBoxLayout()
        input_layout.addWidget(self.url_input)
        input_layout.addWidget(self.download_btn)
        content.addLayout(input_layout)

        # PRESETS (só um selecionado por vez)
        self.preset_group = QButtonGroup(self)
        self.preset_group.setExclusive(True)
        presets_layout = QHBoxLayout()
        for name in PRESETS:
            btn = QPushButton(name)
            btn.setCheckable(True)
            self.preset_group.addButton(btn)
            presets_layout.addWidget(btn)
        self.preset_group.buttonClicked.connect(self.select_preset)
        content.addLayout(presets_layout)

        # FORMATOS (só um selecionado por vez)
        self.format_layout = QHBoxLayout()
        self.format_group = QButtonGroup(self)
        self.format_group.setExclusive(True)
        content.addLayout(self.format_layout)

        # PASTA
        self.folder_label = QLabel("📁 Nenhuma pasta selecionada")
        self.folder_btn = QPushButton("Escolher Pasta")
        self.folder_btn.clicked.connect(self.select_folder)

        folder_layout = QHBoxLayout()
        folder_layout.addWidget(self.folder_label, 1)
        folder_layout.addWidget(self.folder_btn)
        content.addLayout(folder_layout)

        # PROGRESS + STATUS
        self.progress = QProgressBar()
        content.addWidget(self.progress)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        content.addWidget(self.status_label)

        # UPDATE
        self.update_btn = QPushButton("Atualizar Sistema")
        self.update_btn.clicked.connect(
            lambda: self.start_background(self.prepare_environment, update=True)
        )
        content.addWidget(self.update_btn)

        self.restart_btn = QPushButton("🔄 Reiniciar para usar a versão nova")
        self.restart_btn.setObjectName("restart")
        self.restart_btn.clicked.connect(self.restart_app)
        self.restart_btn.hide()
        content.addWidget(self.restart_btn)

        self.version_label = QLabel(f"yt-dlp {YTDLP_VERSION}")
        self.version_label.setObjectName("version")
        content.addWidget(self.version_label)
        content.addStretch()

        frame = QFrame()
        frame.setLayout(content)
        main_layout.addWidget(frame)

        # começa com o primeiro preset marcado
        first = self.preset_group.buttons()[0]
        first.setChecked(True)
        self.select_preset(first)

    def on_status(self, text):
        self.status_label.setText(text)

    def on_progress(self, value):
        self.progress.setValue(value)

    def on_busy(self, busy):
        self.working = busy
        self.download_btn.setEnabled(not busy)
        self.update_btn.setEnabled(not busy)

    def on_ffmpeg_ready(self, path):
        self.ffmpeg_path = Path(path) if path else None

    def on_deno_ready(self, path):
        self.deno_path = Path(path) if path else None

    def on_restart_needed(self):
        self.restart_btn.show()

    def restart_app(self):
        env = dict(os.environ)
        # faz o .exe novo extrair seus arquivos do zero (PyInstaller onefile)
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        if IS_FROZEN:
            cmd = [sys.executable] + sys.argv[1:]
        else:
            cmd = [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:]
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if IS_WINDOWS else 0
        try:
            subprocess.Popen(cmd, env=env, close_fds=True, creationflags=flags)
        except Exception as e:
            self.on_status(f"⚠️ Não consegui reiniciar sozinho ({e}). Feche e abra o programa.")
            return
        QApplication.quit()

    def start_background(self, func, *args, **kwargs):
        if self.working:
            return
        self.signals.busy.emit(True)

        def runner():
            try:
                func(*args, **kwargs)
            except Exception as e:
                self.signals.status.emit(f"❌ Erro inesperado: {e}")
            finally:
                self.signals.busy.emit(False)

        Thread(target=runner, daemon=True).start()

    # ---------------- AMBIENTE ----------------
    def prepare_environment(self, update=False):
        self.signals.status.emit("⚙️ Preparando sistema...")

        ytdlp_msg = self.update_ytdlp() if update else None

        ffmpeg = self.setup_ffmpeg()
        self.signals.ffmpeg_ready.emit(str(ffmpeg) if ffmpeg else "")
        if not ffmpeg:
            return  # a mensagem de erro do setup_ffmpeg continua na tela

        deno = self.setup_deno()
        self.signals.deno_ready.emit(str(deno) if deno else "")

        self.signals.progress.emit(0)
        msg = ytdlp_msg or "✅ Sistema pronto"
        if not deno:
            msg += "  (⚠️ Deno não instalado: alguns vídeos do YouTube podem falhar)"
        self.signals.status.emit(msg)

    # ---------- atualização do yt-dlp (sem cmd/pip) ----------
    def update_ytdlp(self):
        """Baixa a última versão do yt-dlp do PyPI. Retorna a mensagem final."""
        self.signals.status.emit("🔎 Procurando atualização do yt-dlp...")
        try:
            info = requests.get(PYPI_URL.format("yt-dlp"), timeout=15).json()
            latest = info["info"]["version"]
        except Exception:
            return f"✅ Sistema pronto (sem internet para checar atualização — yt-dlp {YTDLP_VERSION})"

        if _version_tuple(latest) <= _version_tuple(YTDLP_VERSION):
            return f"✅ Sistema pronto — yt-dlp {YTDLP_VERSION} já é a versão mais nova"

        # já baixou essa versão antes e só falta reiniciar?
        try:
            pendente = YTDLP_POINTER.read_text(encoding="utf-8")
        except OSError:
            pendente = ""
        if f"yt_dlp-{latest}-" in pendente or f"yt_dlp-{latest}." in pendente:
            self.signals.restart_needed.emit()
            return f"✅ yt-dlp {latest} já baixado — clique em Reiniciar"

        self.signals.status.emit(f"⬇ Baixando yt-dlp {latest}...")
        YTDLP_DIR.mkdir(parents=True, exist_ok=True)
        try:
            ytdlp_whl = self._download_wheel(info, "yt_dlp/__init__.py")

            # o yt-dlp exige uma versão exata do yt-dlp-ejs (scripts do YouTube)
            arquivos = [ytdlp_whl.name]
            with zipfile.ZipFile(ytdlp_whl) as z:
                meta = next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))
                texto = z.read(meta).decode("utf-8", "replace")
            pin = re.search(r"Requires-Dist:\s*yt-dlp-ejs\s*==\s*([\w.]+)", texto)
            if pin:
                ejs_info = requests.get(
                    f"https://pypi.org/pypi/yt-dlp-ejs/{pin.group(1)}/json", timeout=15
                ).json()
                ejs_whl = self._download_wheel(ejs_info, "yt_dlp_ejs/__init__.py")
                arquivos.append(ejs_whl.name)
        except Exception as e:
            self.signals.progress.emit(0)
            return f"⚠️ Não foi possível atualizar o yt-dlp ({e}). Usando {YTDLP_VERSION}."

        # só aponta para a versão nova depois que tudo baixou certo
        tmp = YTDLP_POINTER.with_suffix(".tmp")
        tmp.write_text(" ".join(arquivos), encoding="utf-8")
        tmp.replace(YTDLP_POINTER)

        self.signals.restart_needed.emit()
        return f"✅ yt-dlp {latest} baixado — clique em Reiniciar para usar"

    def _download_wheel(self, pypi_info, must_contain):
        wheel = next(
            u for u in pypi_info["urls"]
            if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("-none-any.whl")
        )
        dest = YTDLP_DIR / wheel["filename"]
        if dest.exists() and zipfile.is_zipfile(dest):
            return dest
        part = dest.with_suffix(".part")
        if not self._download_file(wheel["url"], part, "zip"):
            raise IOError(f"falha ao baixar {wheel['filename']}")
        with zipfile.ZipFile(part) as z:
            if must_contain not in z.namelist():
                part.unlink(missing_ok=True)
                raise IOError(f"{wheel['filename']} inválido")
        part.replace(dest)
        return dest

    # ---------- Deno (necessário para o YouTube) ----------
    def setup_deno(self):
        found = shutil.which("deno")
        if found:
            return Path(found)
        local = find_exe_in(DENO_DIR, DENO_EXE)
        if local:
            return local / DENO_EXE
        if not IS_WINDOWS:
            return None

        self.signals.status.emit("⬇ Baixando Deno (só na primeira vez)...")
        DENO_DIR.mkdir(parents=True, exist_ok=True)
        zip_path = DENO_DIR / "deno.zip"
        if not any(self._download_file(u, zip_path, "zip") for u in DENO_URLS):
            return None
        try:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(DENO_DIR)
        except Exception:
            return None
        finally:
            zip_path.unlink(missing_ok=True)
        local = find_exe_in(DENO_DIR, DENO_EXE)
        return local / DENO_EXE if local else None

    def setup_ffmpeg(self):
        # 1. já existe no sistema?
        ffmpeg_global = shutil.which("ffmpeg")
        if ffmpeg_global:
            return Path(ffmpeg_global).parent

        # 2. embutido no .exe / ao lado do script, ou já baixado antes
        for folder in (resource_path("ffmpeg"), FFMPEG_DIR):
            found = find_ffmpeg_in(folder)
            if found:
                return found

        if not IS_WINDOWS:
            self.signals.status.emit("❌ FFmpeg não encontrado. Instale pelo gerenciador de pacotes.")
            return None

        # 3. baixar
        FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
        zip_path = FFMPEG_DIR / "ffmpeg.zip"
        part_path = FFMPEG_DIR / "ffmpeg.zip.part"

        for url in FFMPEG_URLS:
            self.signals.status.emit("⬇ Baixando FFmpeg (só na primeira vez)...")
            if self._download_file(url, part_path):
                part_path.replace(zip_path)
                break
        else:
            part_path.unlink(missing_ok=True)
            self.signals.status.emit("❌ Falha ao baixar FFmpeg. Verifique a internet e clique em 'Atualizar Sistema'.")
            return None

        # 4. extrair
        self.signals.status.emit("📦 Extraindo FFmpeg...")
        try:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(FFMPEG_DIR)
        except Exception as e:
            self.signals.status.emit(f"❌ Erro ao extrair FFmpeg: {e}")
            return None
        finally:
            zip_path.unlink(missing_ok=True)

        self.signals.progress.emit(0)
        found = find_ffmpeg_in(FFMPEG_DIR)
        if not found:
            self.signals.status.emit("❌ FFmpeg extraído, mas ffmpeg.exe não foi encontrado")
        return found

    def _download_file(self, url, dest, kind="zip"):
        """Baixa e confere se o arquivo veio inteiro e é um zip válido."""
        try:
            with requests.get(url, stream=True, timeout=30) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(1024 * 256):
                        f.write(chunk)
                        done += len(chunk)
                        if total:
                            self.signals.progress.emit(int(done * 100 / total))

            if total and done != total:
                raise IOError(f"download incompleto ({done} de {total} bytes)")
            if kind == "zip" and not zipfile.is_zipfile(dest):
                raise IOError("arquivo baixado não é um zip válido")
            return True
        except Exception as e:
            print(f"Erro baixando {url}: {e}", file=sys.stderr)
            Path(dest).unlink(missing_ok=True)
            return False

    # ---------------- SELEÇÕES ----------------
    def select_preset(self, btn):
        tipo, formato_padrao = PRESETS[btn.text()]
        self.current_preset = tipo
        self.update_formats(tipo, formato_padrao)

    def update_formats(self, tipo, padrao=None):
        for btn in self.format_group.buttons():
            self.format_group.removeButton(btn)
            self.format_layout.removeWidget(btn)
            btn.deleteLater()

        for f in FORMATOS[tipo]:
            btn = QPushButton(f)
            btn.setCheckable(True)
            self.format_group.addButton(btn)
            self.format_layout.addWidget(btn)
            if f == padrao:
                btn.setChecked(True)

        if not self.format_group.checkedButton():
            self.format_group.buttons()[0].setChecked(True)

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Escolher Pasta")
        if folder:
            self.output_path = Path(folder)
            self.folder_label.setText(f"📁 {folder}")

    # ---------------- DOWNLOAD ----------------
    def download(self):
        if self.working:
            return

        if not self.ffmpeg_path:
            self.on_status("⚠️ FFmpeg não está pronto. Aguarde ou clique em 'Atualizar Sistema'.")
            return

        url = self.url_input.text().strip()
        if not url:
            self.on_status("⚠️ Coloca o link")
            return

        if not self.output_path:
            self.on_status("⚠️ Escolhe uma pasta")
            return

        checked = self.format_group.checkedButton()
        formato = checked.text().lower() if checked else "mp3"

        self.progress.setValue(0)
        self.start_background(self._run_download, url, formato, self.current_preset, self.output_path)

    def _progress_hook(self, d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                pct = int(d.get("downloaded_bytes", 0) * 100 / total)
                self.signals.progress.emit(min(pct, 100))
        elif d["status"] == "finished":
            self.signals.progress.emit(100)
            self.signals.status.emit("🎛️ Convertendo...")

    def _run_download(self, url, formato, preset, output_path):
        self.signals.status.emit("⬇ Baixando...")

        opts = {
            "outtmpl": str(output_path / "%(title)s.%(ext)s"),
            "progress_hooks": [self._progress_hook],
            "ffmpeg_location": str(self.ffmpeg_path),
            "logger": _QuietLogger(),
            "noprogress": True,
            "no_color": True,
            "noplaylist": True,
            "windowsfilenames": True,
            # se o yt-dlp-ejs local não servir, permite baixar os scripts do GitHub
            "remote_components": ["ejs:github"],
        }
        if self.deno_path:
            opts["js_runtimes"] = {"deno": {"path": str(self.deno_path)}}

        if preset == "audio":
            opts["format"] = "bestaudio/best"
            pp = {"key": "FFmpegExtractAudio", "preferredcodec": formato}
            if formato == "mp3":
                pp["preferredquality"] = "320"
            opts["postprocessors"] = [pp]
        else:
            if formato == "mp4":
                # prefere streams compatíveis com MP4 (H.264 + AAC) para tocar em qualquer lugar
                opts["format"] = "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b"
            else:
                opts["format"] = "bv*+ba/b"
            opts["merge_output_format"] = formato

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception as e:
            msg = str(e).replace("ERROR: ", "")
            self.signals.status.emit(f"❌ Erro: {msg}")
            return

        self.signals.status.emit("✅ Download concluído")
        if IS_WINDOWS:
            try:
                os.startfile(str(output_path))
            except OSError:
                pass

    def styles(self):
        return """
        QWidget {
            background-color: #121212;
            color: white;
            font-family: Arial;
        }

        QPushButton {
            background-color: #181818;
            border: none;
            padding: 10px;
            border-radius: 8px;
            color: white;
        }

        QPushButton:hover {
            background-color: #282828;
        }

        QPushButton:checked {
            background-color: #1DB954;
            color: black;
        }

        QPushButton#restart {
            background-color: #1DB954;
            color: black;
            font-weight: bold;
        }

        QLabel#version {
            color: #777;
            font-size: 11px;
        }

        QPushButton:disabled {
            color: #666;
        }

        QLineEdit {
            padding: 10px;
            border-radius: 8px;
            background-color: #2a2a2a;
            border: none;
            color: white;
        }

        QProgressBar {
            height: 10px;
            border-radius: 5px;
            background-color: #2a2a2a;
            text-align: center;
        }

        QProgressBar::chunk {
            background-color: #1DB954;
            border-radius: 5px;
        }
    """


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = DownloaderApp()
    window.show()
    sys.exit(app.exec())
