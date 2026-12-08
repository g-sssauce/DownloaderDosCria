# Downloader dos Cria

Programa para Windows que baixa áudio e vídeo do YouTube (e de outros sites suportados pelo [yt-dlp](https://github.com/yt-dlp/yt-dlp)).

## Como usar

1. Baixe o `DownloaderDosCria.exe` na página de [Releases](https://github.com/g-sssauce/DownloaderDosCria/releases/latest).
2. Abra o programa. Na primeira vez ele baixa sozinho o FFmpeg e o Deno, então pode demorar um pouco.
3. Cole o link, escolha o preset e o formato, escolha a pasta e clique em **⬇ Download**.

| Preset | Formato padrão | Formatos |
|---|---|---|
| 🎹 Produção | WAV | MP3, WAV, FLAC |
| 📱 Referência | MP3 (320 kbps) | MP3, WAV, FLAC |
| 💽 Arquivo | FLAC | MP3, WAV, FLAC |
| 🎬 Vídeo | MP4 | MP4, MKV |

## Atualização

O programa confere sozinho, ao abrir, se existe uma versão nova do yt-dlp. Se existir, ele baixa e mostra o botão **🔄 Reiniciar**. Também dá para conferir na hora pelo botão **Atualizar Sistema**.

Os arquivos baixados pelo programa ficam em `%LOCALAPPDATA%\DownloaderDosCria`.

## Gerar o .exe a partir do código

Precisa do [Python](https://www.python.org/downloads/) instalado. Dê dois cliques no `gerar_exe.bat`. O programa sai em `dist\DownloaderDosCria.exe`.
