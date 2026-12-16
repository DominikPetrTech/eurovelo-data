<?php
// Rider closure reports from the bike camera (kamera.html).
// POST  report.php                      → saves one report (+ photo) for review; nothing goes live by itself
// GET   report.php?key=…                → JSON list of reports (newest first), for the AI review
// GET   report.php?key=…&photo=<id>     → the report's photo
// GET   report.php?key=…&done=<id>&verdict=added|rejected&why=…  → marks a report as reviewed
// Reports live in reports/ next to this file; direct web access to that folder is blocked.

$REVIEW_KEY = 'ZMEN-TOTO-HESLO';   // change before upload; the review task uses it
$DIR = __DIR__ . '/reports';
$MAX_PHOTO = 2500000;              // bytes
$MAX_PER_HOUR = 30;                // reports per IP

if (!is_dir($DIR)) { @mkdir($DIR, 0755, true); }
if (!file_exists("$DIR/.htaccess")) {
  // works on Apache 2.4 (mod_authz_core) and 2.2 alike; mixing both directives can give a 500
  @file_put_contents("$DIR/.htaccess", "<IfModule mod_authz_core.c>\n  Require all denied\n</IfModule>\n<IfModule !mod_authz_core.c>\n  Order allow,deny\n  Deny from all\n</IfModule>\n");
}
header('Cache-Control: no-store');

function out($code, $data) { http_response_code($code); header('Content-Type: application/json; charset=utf-8'); echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES); exit; }
function keyOk($k) { global $REVIEW_KEY; return $REVIEW_KEY !== 'ZMEN-TOTO-HESLO' && is_string($k) && hash_equals($REVIEW_KEY, $k); }
function validId($id) { return is_string($id) && preg_match('/^[0-9]{8}-[0-9]{6}-[a-f0-9]{8}$/', $id); }

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
  // simple per-IP limit
  $ip = hash('sha256', ($_SERVER['REMOTE_ADDR'] ?? '') . 'evnav');
  $rl = "$DIR/.rate-" . substr($ip, 0, 16);
  $times = array_filter(array_map('intval', explode(',', @file_get_contents($rl) ?: '')), function ($t) { return $t > time() - 3600; });
  if (count($times) >= $MAX_PER_HOUR) out(429, ['error' => 'too many reports']);
  $times[] = time(); @file_put_contents($rl, implode(',', $times));
  // photos can show people and number plates: keep them only 90 days
  foreach (glob("$DIR/*.jpg") as $old) if (filemtime($old) < time() - 90 * 86400) @unlink($old);

  $lat = filter_var($_POST['lat'] ?? null, FILTER_VALIDATE_FLOAT);
  $lon = filter_var($_POST['lon'] ?? null, FILTER_VALIDATE_FLOAT);
  if ($lat === false || $lon === false || $lat < 34 || $lat > 72 || $lon < -25 || $lon > 45) out(400, ['error' => 'bad position']);
  $json = function ($k) { $v = json_decode($_POST[$k] ?? 'null', true); return is_array($v) ? $v : null; };
  $id = gmdate('Ymd-His') . '-' . bin2hex(random_bytes(4));
  $r = [
    'id' => $id, 'time' => gmdate('c'), 'status' => 'new',
    'lat' => round($lat, 6), 'lon' => round($lon, 6),
    'heading' => (int)($_POST['heading'] ?? 0), 'route_bearing' => (int)($_POST['route_bearing'] ?? 0),
    'speed_kmh' => (float)($_POST['speed'] ?? 0),
    'note' => mb_substr((string)($_POST['note'] ?? ''), 0, 200),
    'dest' => mb_substr((string)($_POST['dest'] ?? ''), 0, 100),
    'device' => substr(preg_replace('/[^a-zA-Z0-9-]/', '', (string)($_POST['device'] ?? '')), 0, 40),
    'way' => $json('way'), 'near_ways' => array_slice($json('near_ways') ?? [], 0, 20),
    'photo' => false,
  ];
  if (!empty($_FILES['photo']['tmp_name']) && $_FILES['photo']['size'] <= $MAX_PHOTO) {
    $info = @getimagesize($_FILES['photo']['tmp_name']);
    if ($info && $info[2] === IMAGETYPE_JPEG && move_uploaded_file($_FILES['photo']['tmp_name'], "$DIR/$id.jpg")) $r['photo'] = true;
  }
  file_put_contents("$DIR/$id.json", json_encode($r, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT));
  out(200, ['ok' => true, 'id' => $id]);
}

// the key may come as ?key=… or as an X-Review-Key header (keeps it out of server access logs)
if (!keyOk($_SERVER['HTTP_X_REVIEW_KEY'] ?? ($_GET['key'] ?? null))) out(403, ['error' => 'key']);

if (isset($_GET['photo'])) {
  $id = $_GET['photo'];
  if (!validId($id) || !file_exists("$DIR/$id.jpg")) out(404, ['error' => 'no photo']);
  header('Content-Type: image/jpeg'); readfile("$DIR/$id.jpg"); exit;
}

if (isset($_GET['done'])) {
  $id = $_GET['done'];
  if (!validId($id) || !file_exists("$DIR/$id.json")) out(404, ['error' => 'no report']);
  $r = json_decode(file_get_contents("$DIR/$id.json"), true);
  $r['status'] = in_array($_GET['verdict'] ?? '', ['added', 'rejected', 'duplicate'], true) ? $_GET['verdict'] : 'reviewed';
  $r['review'] = ['time' => gmdate('c'), 'why' => mb_substr((string)($_GET['why'] ?? ''), 0, 500)];
  file_put_contents("$DIR/$id.json", json_encode($r, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT));
  out(200, ['ok' => true]);
}

$status = $_GET['status'] ?? 'new';
$list = [];
foreach (glob("$DIR/*.json") as $f) {
  $r = json_decode(file_get_contents($f), true);
  if (!$r || ($status !== 'all' && $r['status'] !== $status)) continue;
  if ($r['photo']) $r['photo_url'] = 'report.php?key=…&photo=' . $r['id'];
  $list[] = $r;
}
usort($list, function ($a, $b) { return strcmp($b['id'], $a['id']); });
out(200, ['count' => count($list), 'reports' => array_slice($list, 0, 200)]);
