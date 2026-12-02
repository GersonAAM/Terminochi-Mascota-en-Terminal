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

La interfaz es **responsiva**: muestra el escenario completo a partir de **102 × 29** caracteres, se centra automáticamente en terminales grandes y se adapta dinámicamente en ventanas más compactas (como `80 × 24` o desde `54 × 19`).

## Cómo se juega
- La primera vez eliges un **gatito, pollito o perrito** bebé, le pones nombre y eliges el modo:
  - **Modo tranquilo**: la mascota solo vive mientras el juego está abierto, ideal para pasar el rato sin preocupaciones.
  - **Con necesidades**: tiene necesidades reales (la comida y la felicidad duran ~2 h, y la energía hasta 4 h si descansó o ~2 h sin dormir), sigue viviendo en segundo plano al encender tu PC y te manda notificaciones tiernas cuando tiene hambre, sueño, te extraña, quiere música o lleva mucho rato al sol. En **Comer → Dejar fruta** puedes dejarle hasta **5 frutas** en su plato si vas a dejar la PC encendida; si pasa **3 horas** con hambre sin comer, se irá de casa para no volver.
- **← / →** para moverte entre botones, **Enter** para seleccionar y **Esc** para volver.
- **Comer**: 10 frutas y 5 verduras. Hay 20 reacciones distintas; cada mascota tiene una fruta favorita y una verdura que odia (¡descúbrelas!).
- **Acariciar** y **Pelota** suben la felicidad (jugar cansa y da un poco de hambre).
- **Jugar (Consola retro)**: en la habitación verás al fondo una consola retro de cartuchos con TV CRT animada y dos mandos. Desde el botón **Jugar** abres el menú de cartuchos con **4 videojuegos arcade coloridos y responsivos** (que suben la felicidad de tu mascota y guardan tus récords en `terminochi_save.json`):
  1. **Snake**: come frutas de colores para crecer sin chocar (`+20 pts` dobles si es la fruta favorita de tu mascota).
  2. **Pong Neón**: juega **contra tu mascota** (`1J vs Mascota`), en **Cooperativo Local 2J** en el mismo teclado (`J1: W/S` + `J2: ↑/↓` sumando rachas y gemas estelares) o en **Duelo Local 2J** (`M` para cambiar de modo).
  3. **Breakout / Arkanoid**: rompe muros arcoíris con tu nave Vaus y atrapa cápsulas de poder (`[E]` Expandir, `[M]` Multibola x3, `[V]` Vida extra y `[B]` Bono).
  4. **Space Invaders**: defiende la galaxia de escuadrones alienígenas neón tras escudos destructibles y derriba el OVNI misterioso (`+100 pts`).
- **Lugar** cambia entre el **Jardín** (más divertido, cansa) y la **Habitación** (recupera energía y tiene la consola retro).
- **Música**: pon audios en la carpeta `music/` — o si tienes instalado [**FreePlay**](https://github.com/GersonAAM/freeplay), Terminochi detecta y carga automáticamente toda tu biblioteca y tus playlists sin necesidad de exportar nada — y tu mascota bailará 7 coreografías (paso lateral, saltitos, giro, patadas, cabeceo, moonwalk y robot). En el jardín bailan las flores, el sol y las mariposas; en la habitación baja una bola disco. Incluye controles de anterior, play/pausa, siguiente, modo aleatorio (`⇄`) y selector de lista/playlist (`♪ Lista`). Además, **mientras suena música la mascota casi no se cansa ni le da hambre rápido** (y en la habitación sigue recuperando energía mientras baila), pensado para dejar Terminochi como reproductor acompañándote mientras trabajas o estudias sin tener que atenderla a cada rato.

La partida se guarda sola en `terminochi_save.json` (cada 20 s, en cada acción y al salir). En **Modo tranquilo** el tiempo solo avanza mientras el juego está abierto; en **Con necesidades** se inicia automáticamente en segundo plano al encender tu PC (puedes detenerlo y quitar el inicio automático con `python terminochi.py --stop-daemon`, o probar las notificaciones con `python terminochi.py --test-notif`). Borra `terminochi_save.json` para empezar con otra mascota.

### Música e integración con FreePlay
No hace falta instalar nada de Python: el juego usa el primer reproductor completo que encuentre en el sistema:
`mpv`, `ffplay` (de ffmpeg), `cvlc` (VLC), `afplay` (macOS), `mpg123`, `pw-play`, `paplay` o `pygame`.
Si no tienes ninguno en Linux, instala por ejemplo `mpv` (`sudo apt install mpv`, `sudo dnf install mpv`, `sudo pacman -S mpv`). Con `ffprobe` (viene con ffmpeg) o con los metadatos de FreePlay se muestra también la duración de la canción.
Si tienes instalado [**FreePlay**](https://github.com/GersonAAM/freeplay), Terminochi lee directamente tu base `musica.db` y tus descargas offline (`.opus`, `.m4a`, etc.) — y con `mpv` reproduce también tus canciones online guardadas — permitiéndote cambiar entre tus playlists desde **Música → ♪ Lista**.
