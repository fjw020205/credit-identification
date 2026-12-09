<?php
$envPath = __DIR__ . '/../crmeb-v8/backend/.env';
$env = is_file($envPath) ? parse_ini_file($envPath, false, INI_SCANNER_RAW) : [];
$host = $env['REDIS_HOSTNAME'] ?? '127.0.0.1';
$port = (int)($env['REDIS_PORT'] ?? 6379);
$password = $env['REDIS_PASSWORD'] ?? '';

$r = new Redis();
$r->connect($host, $port, 2);
if ($password !== '') {
    $r->auth($password);
}
$pong = $r->ping();
echo ($pong === true || $pong === 'PONG' || $pong === '+PONG') ? 'PONG' : (string)$pong, PHP_EOL;
$r->close();
