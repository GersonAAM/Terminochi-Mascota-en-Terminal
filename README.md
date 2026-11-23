# TERMINOCHI

Mascota virtual para la terminal, hecha con ASCII art. Solo usa Python 3, sin instalar nada más. Funciona en **Windows** y **Linux** (también macOS) con el mismo código.

| Sistema | Cómo jugar |
|---|---|
| Windows | doble clic en `jugar.bat` (o `python terminochi.py`) |
| Linux / macOS | `./jugar.sh` en una terminal (la primera vez: `chmod +x jugar.sh`), o `sh jugar.sh` |

`jugar.sh` es un script POSIX `sh`, así que funciona en cualquier distro (Debian/Ubuntu, Fedora, Arch, openSUSE...). Busca `python3`, fuerza UTF-8 y, si lo abres con doble clic desde el gestor de archivos, se abre solo en una terminal.

![Michi bailando en el jardín](docs/capturas/baile.gif)

## Capturas

| Elige a tu mascota | El jardín |
|:---:|:---:|
| ![Pantalla para elegir gatito, pollito o perrito](docs/capturas/seleccion.png) | ![El gatito en el jardín](docs/capturas/jardin.png) |
| **Hora de comer** | **Fiesta disco en la habitación** |
| ![El pollito comiendo una fresa](docs/capturas/comer.png) | ![El perrito bailando con la bola disco](docs/capturas/disco.png) |

La interfaz mide **102 × 29** caracteres: si la ventana es más pequeña, el juego te avisa
(maximízala o reduce el zoom con `Ctrl` + `-`).

## Cómo se juega
- La primera vez eliges un **gatito, pollito o perrito** bebé, le pones nombre y eliges el modo:
  - **Modo tranquilo**: la mascota solo vive mientras el juego está abierto, ideal para pasar el rato sin preocupaciones.
  - **Con necesidades**: tiene necesidades reales (la comida y la felicidad duran ~2 h, y la energía hasta 4 h si descansó o ~2 h sin dormir), sigue viviendo en segundo plano al encender tu PC y te manda notificaciones tiernas cuando tiene hambre, sueño, te extraña, quiere música o lleva mucho rato al sol. En **Comer → Dejar fruta** puedes dejarle hasta **5 frutas** en su plato si vas a dejar la PC encendida; si pasa **3 horas** con hambre sin comer, se irá de casa para no volver.
- **← / →** para moverte entre botones, **Enter** para seleccionar y **Esc** para volver.
- **Comer**: 10 frutas y 5 verduras. Hay 20 reacciones distintas; cada mascota tiene una fruta favorita y una verdura que odia (¡descúbrelas!).
- **Acariciar** y **Pelota** suben la felicidad (jugar cansa y da un poco de hambre).
- **Lugar** cambia entre el **Jardín** (más divertido, cansa) y la **Habitación** (recupera energía).
- **Música**: pon audios en la carpeta `music/` y tu mascota bailará 7 coreografías (paso lateral, saltitos, giro, patadas, cabeceo, moonwalk y robot). En el jardín bailan las flores, el sol y las mariposas; en la habitación baja una bola disco. Botones: anterior, play/pausa y siguiente. El recuadro muestra el nombre de la canción sin la extensión y una barra con el tiempo.

La partida se guarda sola en `terminochi_save.json` (cada 20 s, en cada acción y al salir). En **Modo tranquilo** el tiempo solo avanza mientras el juego está abierto; en **Con necesidades** se inicia automáticamente en segundo plano al encender tu PC (puedes detenerlo y quitar el inicio automático con `python terminochi.py --stop-daemon`, o probar las notificaciones con `python terminochi.py --test-notif`). Borra `terminochi_save.json` para empezar con otra mascota.

### Música en Linux / macOS
No hace falta instalar nada de Python: el juego usa el primer reproductor que encuentre en el sistema:
`mpv`, `ffplay` (de ffmpeg), `cvlc` (VLC), `afplay` (macOS), `mpg123`, `pw-play` o `paplay`.
Si `pygame` está instalado, se usa ese. Si no tienes ninguno, instala por ejemplo `mpv`
(`sudo apt install mpv`, `sudo dnf install mpv`, `sudo pacman -S mpv`). Con `ffprobe` (viene con ffmpeg) además se muestra la duración de la canción.
