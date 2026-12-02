$files = @(
    ".\frontend\src\pages\DetalleActa.jsx",
    ".\frontend\src\pages\Usuarios.jsx"
)

$cp1252 = [System.Text.Encoding]::GetEncoding(1252)
$utf8Strict = New-Object System.Text.UTF8Encoding($false, $true)
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$c1 = [string][char]0x00C3
$c2 = [string][char]0x00C2

$pattern = [regex]::Escape($c1) + ".|" + [regex]::Escape($c2) + "."

foreach ($file in $files) {

    $path = (Resolve-Path $file).Path
    $backup = "$path.pre-encoding-fix.bak"

    if (-not (Test-Path $backup)) {
        Copy-Item $path $backup
    }

    $lines = [System.IO.File]::ReadAllLines(
        $path,
        [System.Text.Encoding]::UTF8
    )

    for ($i = 0; $i -lt $lines.Length; $i++) {

        if ([regex]::IsMatch($lines[$i], $pattern)) {

            $lines[$i] = [regex]::Replace(
                $lines[$i],
                $pattern,
                {
                    param($m)

                    try {
                        $bytes = $cp1252.GetBytes($m.Value)
                        return $utf8Strict.GetString($bytes)
                    }
                    catch {
                        return $m.Value
                    }
                }
            )
        }
    }

    [System.IO.File]::WriteAllLines(
        $path,
        $lines,
        $utf8NoBom
    )

    Write-Host "Corregido: $file" -ForegroundColor Green
}

Write-Host "Proceso terminado." -ForegroundColor Cyan