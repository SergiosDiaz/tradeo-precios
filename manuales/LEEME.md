# Imágenes manuales

Fotos o escaneos de cartas que no están en ninguna web (por ejemplo, McDonald's 2026 en español).

Ruta: `manuales/<expansión>/<idioma>/<número>.jpg` (también `.png` o `.webp`). Ejemplo:
`manuales/2026me/es/1.jpg` … `manuales/2026me/es/15.jpg`.

- `<expansión>`: el id que usa la app (`2026me`, `me07`, `ja-M7`…).
- `<idioma>`: `es`, `en`, `fr`, `de`, `it` o `pt`.
- `<número>`: el de la carta, con o sin ceros delante.

En la siguiente ejecución, el robot las pone como imagen de esas cartas en ese idioma; cuando estén todas las de una
expansión, ese idioma deja de salir como «Próximamente». Mejor recortadas a la carta, de frente, de unos 600 px de ancho.
