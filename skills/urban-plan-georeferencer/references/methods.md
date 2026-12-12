# Cómo se coloca una hoja

Todo trabaja sobre el **render** de la hoja (sirve igual para PDF vectorial y escaneado) y contra una **referencia** ya georreferenciada en UTM ETRS89 (parcelas del Catastro, u otra capa oficial).

## Lectura de la hoja (`ugr_pdf.py`)
- **Marco del mapa**: la celda más grande delimitada por las líneas largas de la lámina (marco exterior, separación con leyenda y cajetín). Si ningún rectángulo tiene los cuatro lados dibujados, `frame_confidence` 0 y pasa al inspector.
- **Escala**: capa de texto → OCR de lo que queda fuera del marco → hermanas de la misma serie → inspector. «1/2000 (A3)» en una lámina A1 se convierte a 1/1000: el OCR a veces lee solo una de las dos.
- **Rasgos**: `ink` (trazos oscuros finos, sobre cualquier fondo) y `fill` (zonas de color).

## Método 1 — Retícula geodésica (`ugr_grid.py`)
Muchas series llevan cruces «+» cada 50, 100, 200… metros. Se detectan (un trazo horizontal y uno vertical cortos que se cortan por su mitad) y se ajusta una retícula cuadrada: su paso en milímetros da la **escala real** (intervalo redondo ÷ paso), su orientación el giro. Falta saber qué nudo es cuál: se encaja la hoja contra la referencia (solo traslación) y se comprueba que los nudos caen en **coordenadas redondas**, en ETRS89 o en ED50 (se prueban los dos; el desplazamiento ED50→ETRS89 se calcula en el sitio). Si caen (a menos de 2,5 mm de papel), los nudos son las anclas: coordenadas exactas, como las que marcaría una persona. Ese redondeo es una validación independiente del encaje: por azar acierta menos de 1 vez de cada 100.

**Retícula de papel.** Hay láminas con una rejilla de cruces cada 100 mm que es del papel, no del terreno (Santa Eulària, NNSS 2011: las cruces están a la misma distancia del marco en todas las hojas). No cae en coordenadas redondas y se descarta (`PAPER_GRID`). Si una hoja «acierta» en una serie donde sus hermanas tienen retícula de papel, se marca sospechosa.

## Método 2 — Encaje contra la referencia (`ugr_match.py`, `ugr_solve.py`)
Dos canales, cada uno contra su homólogo: trazos ↔ linderos de parcela; zonas de color ↔ parcelas urbanas rellenas (manzanas). Correlación normalizada sobre imágenes suavizadas.
1. **Posición gruesa** en todo el municipio (± 1 km), a ≥ 1 mm de papel por píxel, para escalas 0,94–1,06 × la nominal y giros −1,5°, 0°, +1,5°. Se guardan varias posiciones candidatas.
2. **Escala y giro** de cada candidata se vuelven a decidir con paso fino (1,5 % y 0,75°), a resolución media y luego fina.
3. **Teselas**: la hoja se parte en 4×3, 5×4 y 6×5 teselas; cada una se encaja sola (±12, ±5 y ±3 mm de papel). Cada tesela es un **punto de control** (su centro ↔ dónde cae). Una semejanza robusta (RANSAC, 2 mm de papel) sobre ellos da la transformación final: corrige escala, giro y posición, y deja residuos reales. Entre picos parecidos (tramas repetidas) gana el más cercano a la colocación de partida.
4. Gana la candidata con más teselas coherentes. Si otra posición lejana reúne más de la mitad, la posición es ambigua.

Esto es lo que al primer intento del prototipo le faltaba: allí la distancia mediana a los linderos no veía un error de escala; aquí una escala mal ajustada rompe la coherencia entre teselas y la validación cruzada.

## Qué no coloca (y sale `UNSOLVED` o no aceptada)
- Hojas sin parcelario reconocible: clasificación 1:10.000 sobre topográfico con curvas de nivel, suelo rústico sin linderos, hojas casi vacías.
- Láminas reescaladas más de un 3 % respecto al cajetín, o escaneadas con giro mayor de 1,5°.
- Series en municipios sin referencia (catastro foral sin capa aportada).
- Hojas con varias ventanas de mapa a distinta escala.
Para esas, el camino sigue siendo el anclaje a mano o, cuando una hoja vecina está anclada, la propagación de la rejilla del backend.

## Datum
La referencia y el resultado están en ETRS89 (UTM del huso del municipio; el backend ajusta en el huso que deduce de la longitud). Un plano anterior a 2012–2015 suele estar en ED50 (unos 90 m al este y 200 m al norte de diferencia): al método 2 le da igual, porque se coloca contra una referencia en ETRS89; el método 1 prueba los dos. ED50→ETRS89 usa `pyproj` si está instalado y, si no, el Helmert regional del IGN (EPSG 1631–1633, ~1,5 m).
