# Música: cómo funciona y qué mirar si no se oye

Dabot y los cuatro Dabot's DJ comparten tres módulos. Viven aquí y los DJ los montan desde
`/opt/dabot/utils` (ver su `docker-compose.yml`):

| Archivo | De qué se ocupa |
|---|---|
| `utils/voice_engine.py` | Que lo que suena **se oiga**: cifrado, reconexiones, calidad de Opus y vigilante |
| `utils/audio_pipeline.py` | Del enlace al sonido: fichas de YouTube, descarga, decodificación, encadenado |
| `utils/music_reco.py` | Recomendaciones y búsquedas en YouTube Music |

El reproductor de Dabot es `utils/music/player.py`; el de los DJ, `musicbot/player.py`. Los botones, el
reparto con los DJ y las órdenes de la web están al lado, en `utils/music/`. Los comandos, en `cogs/music.py`.

## Si «avanza pero no suena»

Ya no debería poder pasar: si nadie puede oír al bot, la canción **espera** y el mensaje dice por qué.
Para comprobarlo:

1. **Registro.** A los 2 segundos de sonar aparece `Se me oye en #canal: cifrado DAVE 1, N paquetes buenos`.
   Si sale `pido entrar otra vez al grupo` o `No consigo que se me oiga`, el problema es el cifrado de Discord.
2. **Versiones.** Al arrancar se escribe `Motor de voz listo: discord.py … · davey …`. Una línea
   `VOZ:` en nivel crítico dice qué falla.
3. **Prueba real.** `scripts/voice_livecheck.py`: un bot pone un pitido y otro comprueba que lo puede oír.

### El apagón del 2 de diciembre de 2026

Discord cifra la voz de extremo a extremo (DAVE, librería `davey`). Al reconstruir la imagen de los DJ
sin versión fija entró `davey` 0.2, que obliga a activar cada clave a mano. `discord.py` 2.7.1 no lo
hace, así que el audio salía sin cifrar y los oyentes lo descartaban sin ningún error. `voice_engine`
activa las claves (con `davey` 0.1 y 0.2) y las versiones están fijadas en los dos `requirements.txt`.

Para que no se repita: las versiones van fijadas (`requirements.lock`), la imagen no se construye si la
voz no puede cargar, `scripts/deploy.sh` prueba la imagen nueva con oyentes de mentira antes de usarla y,
al arrancar, Dabot avisa en el canal de errores si con lo instalado no se le oiría.

**Antes de subir `discord.py` o `davey`:** pasar `tests/test_voice_engine.py` (lo hace `scripts/deploy.sh`).

## Cosas de YouTube que no se ven en el código

- No entrega el audio hasta que «pasaría el anuncio»: responde **403** unos 2 segundos (10-20 en algún
  videoclip). No es un error: se va probando. yt-dlp espera de más.
- El audio sale del cliente `tv_samsung` y hacen falta cookies. Sin ellas, casi todo da
  «Sign in to confirm you're not a bot».
- Las direcciones del audio valen solo para la IP que pidió la ficha, que sale por IPv4. El servidor
  tiene IPv6: hay que forzar IPv4.

## Pruebas

`tests/voice_lab.py` es un Discord de mentira (puerta de enlace, servidor de voz y oyentes que
descifran). Con él se prueban los dos motores de verdad, sin red ni tokens:

- `tests/test_voice_engine.py`: cifrado, cortes, silencios, gente que entra y sale.
- `tests/test_audio_pipeline.py`: descargas que se cortan, 403, archivos rotos, encadenado.
- `tests/test_music_lab.py`: el reproductor de Dabot.
- `tests/test_dj_music_lab.py`: el de los DJ (necesita su código en `/opt/dabot-dj`).
