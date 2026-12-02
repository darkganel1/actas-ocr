const fs = require('fs/promises');
const path = require('path');
const os = require('os');
const { execFile } = require('child_process');
const { promisify } = require('util');
const crypto = require('crypto');

const ejecutar = promisify(execFile);
const raizProyecto = path.resolve(__dirname, '../../..');

const resolverRuta = (configuracion, valorPredeterminado) => {
  const valor = configuracion || valorPredeterminado;
  return path.isAbsolute(valor) ? valor : path.resolve(raizProyecto, valor);
};

const procesarPDF = async (archivo) => {
  if (!archivo || !Buffer.isBuffer(archivo.buffer) || archivo.buffer.length === 0) {
    throw new Error('No se recibió un archivo PDF válido.');
  }

  const directorioTemporal = await fs.mkdtemp(
    path.join(os.tmpdir(), 'registro-actas-')
  );

  let pasoActual = 'preparación';

  try {
    const rutaPDF = path.join(directorioTemporal, 'documento.pdf');
    const rutaOCRia = path.join(directorioTemporal, 'resultado_ocria.json');

    await fs.writeFile(rutaPDF, archivo.buffer);

    const sha256 = crypto
      .createHash('sha256')
      .update(archivo.buffer)
      .digest('hex');

    // Configuración independiente de OCRia. El entorno y los archivos de PaddleOCR se conservan sin cambios.
    const lit = resolverRuta(
      process.env.OCRIA_LIT,
      '.venv-ocria/Scripts/lit.exe'
    );
    const python = resolverRuta(
      process.env.OCRIA_PYTHON,
      '.venv-ocria/Scripts/python.exe'
    );
    const adaptador = resolverRuta(
      process.env.OCRIA_ADAPTER,
      'ocr/ocria/adapter.py'
    );

    const dpi = String(process.env.OCRIA_DPI || '300');
    if (!/^\d+$/.test(dpi) || Number(dpi) < 72 || Number(dpi) > 600) {
      throw new Error('OCRIA_DPI debe ser un número entero entre 72 y 600.');
    }

    const identificador = crypto.randomUUID();
    const directorioSalida = path.join(
      raizProyecto,
      'storage',
      'ocria',
      `proceso_${identificador}`
    );
    await fs.mkdir(directorioSalida, { recursive: true });

    const rutaResultadoOCRia = path.join(
      directorioSalida,
      'resultado_ocria.json'
    );
    const rutaResultadoAdaptado = path.join(
      directorioSalida,
      'resultado_ocria_v5.json'
    );

    // Paso 1: LiteParse ejecuta OCRia-nano y genera el JSON bruto.
    pasoActual = 'OCRia / LiteParse';
    await ejecutar(
      lit,
      [
        'parse', rutaPDF,
        '--format', 'json',
        '--dpi', dpi,
        '--extract-blocks',
        '-o', rutaResultadoOCRia
      ],
      {
        cwd: raizProyecto,
        windowsHide: true,
        timeout: 600000,
        maxBuffer: 30 * 1024 * 1024
      }
    );
    await fs.access(rutaResultadoOCRia);

    // Paso 2: adaptar el JSON con v5 al contrato consumido por el frontend.
    pasoActual = 'adaptador OCRia v5';
    await ejecutar(
      python,
      [
        adaptador,
        rutaResultadoOCRia,
        '--dpi', dpi,
        '-o', rutaResultadoAdaptado
      ],
      {
        cwd: raizProyecto,
        windowsHide: true,
        timeout: 600000,
        maxBuffer: 30 * 1024 * 1024
      }
    );

    pasoActual = 'lectura del resultado';
    const contenido = await fs.readFile(rutaResultadoAdaptado, 'utf8');
    const resultado = JSON.parse(contenido);

    if (!resultado || typeof resultado !== 'object' || !resultado.campos) {
      throw new Error(
        'El adaptador OCRia generó un JSON sin la estructura de campos esperada.'
      );
    }

    return { sha256, resultado };

  } catch (error) {
    console.error(`Error en servicio OCR (${pasoActual}):`, error.message);

    if (error.stdout) {
      console.error('OCR STDOUT:', String(error.stdout).slice(-5000));
    }
    if (error.stderr) {
      console.error('OCR STDERR:', String(error.stderr).slice(-5000));
    }

    if (
      error.killed ||
      error.code === 'ETIMEDOUT' ||
      error.signal === 'SIGTERM'
    ) {
      throw new Error(
        `El paso ${pasoActual} superó el límite de procesamiento de 10 minutos.`
      );
    }

    if (error.code === 'ENOENT') {
      throw new Error(
        `No se encontró el ejecutable o archivo requerido durante el paso: ${pasoActual}. Verifica OCRIA_LIT, OCRIA_PYTHON y OCRIA_ADAPTER.`
      );
    }

    if (error instanceof SyntaxError) {
      throw new Error(
        'OCRia terminó, pero el resultado generado no contiene JSON válido.'
      );
    }

    throw new Error(
      error.message || `No fue posible procesar el documento durante: ${pasoActual}.`
    );

  } finally {
    // Solo se eliminan los archivos temporales de entrada.
    // Los JSON bruto y adaptado permanecen en storage/ocria para auditoría.
    await fs.rm(directorioTemporal, {
      recursive: true,
      force: true
    });
  }
};

module.exports = { procesarPDF };
