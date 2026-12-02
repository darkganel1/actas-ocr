-- Actas OCR: catalogos iniciales de roles y permisos.
-- Los nombres y claves son los que consulta el backend.

INSERT INTO `roles` (`nombre`, `descripcion`)
VALUES
  ('Administrador', 'Acceso completo a la administración del sistema'),
  ('Capturista', 'Captura, consulta y visualización de actas')
ON DUPLICATE KEY UPDATE
  `descripcion` = VALUES(`descripcion`);

INSERT INTO `permisos` (`clave`, `descripcion`)
VALUES
  ('actas.capturar', 'Permite capturar y procesar actas'),
  ('actas.consultar', 'Permite consultar actas registradas'),
  ('documentos.ver', 'Permite visualizar documentos PDF')
ON DUPLICATE KEY UPDATE
  `descripcion` = VALUES(`descripcion`);

INSERT IGNORE INTO `roles_permisos` (`id_rol`, `id_permiso`)
SELECT r.`id_rol`, p.`id_permiso`
FROM `roles` AS r
CROSS JOIN `permisos` AS p
WHERE r.`nombre` IN ('Administrador', 'Capturista')
  AND p.`clave` IN ('actas.capturar', 'actas.consultar', 'documentos.ver');
