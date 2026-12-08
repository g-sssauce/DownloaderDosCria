import sys
import os

# Em .exe gerado com console=False (PyInstaller --windowed), sys.stdout e
# sys.stderr são None e o yt-dlp quebra ao tentar escrever neles.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import shutil
import subprocess
import zipfile
from pathlib import Path
from threading import Thread

import requests
import yt_dlp
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QProgressBar,
    QFileDialog, QFrame, QButtonGroup
)

APP_NAME = "DownloaderDosCria"
IS_FROZEN = getattr(sys, "frozen", False)
IS_WINDOWS = os.name == "nt"
FFMPEG_EXE = "ffmpeg.exe" if IS_WINDOWS else "ffmpeg"

# Pasta fixa para o FFmpeg (não depende de onde o .exe foi aberto)
if IS_WINDOWS and os.environ.get("LOCALAPPDATA"):
    DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / APP_NAME
else:
    DATA_DIR = Path.home() / f".{APP_NAME.lower()}"
FFMPEG_DIR = DATA_DIR / "ffmpeg"

FFMPEG_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip",
]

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


def find_ffmpeg_in(folder):
    folder = Path(folder)
    if not folder.exists():
        return None
    for root, _, files in os.walk(folder):
        if FFMPEG_EXE in files:
            return Path(root)
    return None


class Signals(QObject):
    """Ponte thread -> interface. Widgets só podem ser mexidos na thread principal."""
    status = pyqtSignal(str)
    progress = pyqtSignal(int)
    busy = pyqtSignal(bool)
    ffmpeg_ready = pyqtSignal(str)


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
        self.working = False

        self.signals = Signals()
        self.signals.status.connect(self.on_status)
        self.signals.progress.connect(self.on_progress)
        self.signals.busy.connect(self.on_busy)
        self.signals.ffmpeg_ready.connect(self.on_ffmpeg_ready)

        self.setStyleSheet(self.styles())
        self.init_ui()

        self.start_background(self.prepare_environment, update=False)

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

        if update:
            self.update_ytdlp()

        ffmpeg = self.setup_ffmpeg()
        self.signals.ffmpeg_ready.emit(str(ffmpeg) if ffmpeg else "")

        if ffmpeg:
            self.signals.status.emit("✅ Sistema pronto")
        # se falhou, a mensagem de erro do setup_ffmpeg continua na tela

    def update_ytdlp(self):
        if IS_FROZEN:
            # Dentro do .exe o yt-dlp está embutido; pip não consegue atualizá-lo.
            self.signals.status.emit(
                f"ℹ️ yt-dlp {yt_dlp.version.__version__} (embutido). "
                "Para atualizar, gere o .exe de novo após 'pip install -U yt-dlp'."
            )
            return
        self.signals.status.emit("⬇ Atualizando yt-dlp...")
        try:
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            if r.returncode == 0:
                self.signals.status.emit("✅ yt-dlp atualizado (reabra o programa para usar a nova versão)")
            else:
                self.signals.status.emit("⚠️ Não foi possível atualizar o yt-dlp")
        except Exception as e:
            self.signals.status.emit(f"⚠️ Falha ao atualizar yt-dlp: {e}")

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
            if self._download_zip(url, part_path):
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

    def _download_zip(self, url, dest):
        """Baixa e confere se o arquivo veio inteiro e é um zip válido."""
        self.signals.status.emit("⬇ Baixando FFmpeg (só na primeira vez)...")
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
            if not zipfile.is_zipfile(dest):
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
        }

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
