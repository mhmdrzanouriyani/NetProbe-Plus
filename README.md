# NetProbe++

A reliable file transfer platform built on top of UDP, written in Python for a Computer Networks course. The point was to understand what TCP actually does for you by rebuilding the important parts ourselves: framing, acknowledgements, retransmission, integrity checks, and flow control.

Later we added a configurable network impairment proxy to test how the protocol holds up under packet loss, delay, duplication, and reordering — without touching a real router.

> Python 3.10+ · No external dependencies except Matplotlib, NumPy, and Streamlit

---

## Why we built it this way

UDP gives you nothing beyond a datagram boundary. No delivery guarantees, no ordering, no duplicate suppression. That makes it a blank canvas for implementing your own reliability layer, which is the whole point of the assignment.

We kept the binary protocol simple but honest: every packet carries a SHA-256 checksum so corruption is detected on arrival, not discovered when the reconstructed file is wrong. The metadata packet includes a full-file SHA-256 digest so the server can verify end-to-end integrity after the last chunk lands.

The simulator sits between client and server as a transparent UDP proxy. The client targets the simulator port; the simulator forwards to the real server with optional impairment applied. Because the proxy never parses NetProbe++ frames — it just shuffles raw datagrams — we did not have to change the codec when we added new impairment modes.

---

## Features

- Custom binary protocol with four packet types: METADATA, DATA, ACK, FIN
- Stop-and-wait ARQ (default) with configurable timeout and retransmission limit
- Selective Repeat sliding window for the DATA phase (metadata and FIN stay stop-and-wait)
- 64-bit SACK bitmap in every ACK for out-of-order delivery feedback
- Per-datagram SHA-256 checksum covering header + payload
- Full-file SHA-256 integrity check at transfer completion
- Duplicate packet detection on both ARQ paths
- Network impairment proxy: configurable loss rate, one-way delay range, duplication probability, and pairwise reordering
- JSON session logs from both client and server sides
- Merged metrics CSV for experiment analysis
- Automated experiment harness (packet size sweep, timeout sweep, loss sweep)
- Matplotlib plots from experiment CSVs
- Streamlit dashboard for browsing logs without extra scripting

---

## Architecture

```
┌──────────┐          ┌────────────┐          ┌──────────┐
│  Client  │ ─ UDP ─▶ │ Simulator  │ ─ UDP ─▶ │  Server  │
│ (sender) │ ◀─ UDP ─ │ (optional) │ ◀─ UDP ─ │(receiver)│
└──────────┘          └────────────┘          └──────────┘
     │                      │                      │
  transfer_*.json      (raw datagrams)        session_*.json
  metrics_history.csv                         metrics_history.csv
```

The simulator is optional. Client and server can talk directly; point the client at the server port and the proxy is bypassed.

Both ends use `common/packet.py` to encode and decode. `utils/metrics.py` defines `TransferMetrics` so the dashboard and experiment harness share the same field names.

---

## Protocol design

### Wire format

**DATA-like packets** (METADATA, DATA, FIN):

```
 0       1       5       9      11      13      45
 +-------+-------+-------+------+-------+-------+------ - -+
 | type  |  seq  | total | wid  | plen  | SHA-256 (32B)| payload |
 | (1B)  | (4B)  | (4B)  | (2B) | (2B)  |              |         |
 +-------+-------+-------+------+-------+--------------+---------+
```

**ACK packets**:

```
 0       1       5       13      45
 +-------+-------+--------+---------------+
 | type  |  ack  |  sack  |  SHA-256 (32B)|
 | (1B)  | (4B)  | (8B)   |               |
 +-------+-------+--------+---------------+
```

All multi-byte fields are big-endian (network order). The checksum covers all header bytes preceding it plus the payload (zeroed checksum field during computation).

### Packet types

| Value | Name     | Purpose |
|-------|----------|---------|
| 0x00  | METADATA | Filename, file size, optional full-file SHA-256. Uses `seq = 0xFFFFFFFF` as a sentinel. |
| 0x01  | DATA     | One chunk of file payload. |
| 0x02  | ACK      | Cumulative acknowledgement + 64-bit selective ACK bitmap. |
| 0x03  | FIN      | Sender signals end of DATA stream. `seq = total_packets`. |

### Selective Repeat ACK semantics

- `ack_number` = highest sequence number received in-order from seq 0 (inclusive). All sequences 0 through `ack_number` are safely on disk.
- `sack_bitmap` bit `i` set means sequence `ack_number + 1 + i` has been received and buffered.
- Special sentinel `ack_number = 0xFFFFFFFE`: no in-order sequence from 0 yet, but bit `i` means sequence `1 + i` is buffered. Used early in a transfer before the first in-order delivery.

---

## Directory layout

```
netprobe_plus/
├── client/            Sender CLI
├── server/            Receiver CLI
├── common/            Shared protocol: packet codec, constants, ACK helpers
├── simulator/         UDP impairment proxy
├── utils/             Metrics model, CSV helpers
├── experiments/       Automated experiment harness
├── analysis/          Matplotlib plot generator
├── dashboard/         Streamlit log viewer
├── docs/              Technical report and presentation notes
├── test_files/        Small sample files for manual testing
├── logs/              Runtime logs (gitignored; .gitkeep tracks the folder)
└── received/          Server output directory (gitignored; .gitkeep tracks the folder)
```

---

## Installation

```bash
git clone https://github.com/mhmdrzanouriyani/netprobe-plus.git
cd netprobe-plus
pip install -r requirements.txt
```

Python 3.10 or later is required. Run everything from the repository root so the package imports (`common`, `utils`, etc.) resolve correctly.

---

## Usage

### Basic transfer (stop-and-wait)

Terminal A — start the server:
```bash
python -m server.server 9000 --output-dir received
```

Terminal B — send a file:
```bash
python -m client.client 127.0.0.1 9000 test_files/sample.txt
```

After the transfer completes, `received/sample.txt` should match the original and the server will print `integrity OK`.

### Sliding window (Selective Repeat)

Both sides must use the same mode:
```bash
# Terminal A
python -m server.server 9000 --mode sliding --output-dir received

# Terminal B
python -m client.client 127.0.0.1 9000 test_files/sample.txt --mode sliding --window-size 8
```

### Client flags

| Flag | Default | Description |
|------|---------|-------------|
| `--chunk-size` | 1024 | Payload bytes per DATA packet |
| `--timeout` | 2.0 | Per-packet ACK wait in seconds |
| `--max-retries` | 5 | Max send attempts before giving up |
| `--mode` | stopwait | `stopwait` or `sliding` |
| `--window-size` | 8 | In-flight DATA packets (sliding mode only) |
| `--logs-dir` | logs/ | Where to write `transfer_*.json` |

---

## Simulator

The network simulator is a transparent UDP proxy that sits between client and server and applies impairment to both directions.

```bash
# Terminal A: server
python -m server.server 9000 --output-dir received

# Terminal B: simulator (client-facing port 9001, forwarding to 9000)
python -m simulator --listen-port 9001 --target-port 9000 \
    --loss-rate 0.05 --delay-min 50 --delay-max 200

# Terminal C: client (targets the simulator, not the server directly)
python -m client.client 127.0.0.1 9001 test_files/sample.txt
```

### Simulator flags

| Flag | Description |
|------|-------------|
| `--loss-rate` | Drop probability per datagram (0.0 to 1.0) |
| `--delay-min` | Minimum one-way delay in milliseconds |
| `--delay-max` | Maximum one-way delay in milliseconds |
| `--dup-rate` | Probability of sending an extra duplicate datagram |
| `--reorder-prob` | Pairwise reorder probability |
| `--simulator off` | Passthrough mode (no impairment, still relays) |

Impairment is applied symmetrically to both directions. The delay model uses a background thread with a monotonic priority queue so the recv loop is never blocked.

---

## Experiments

The experiment harness spawns server, optional simulator, and client as subprocesses, waits for completion, merges the newest JSON logs, and writes a CSV row.

```bash
python -m experiments all           # run all three suites
python -m experiments packet-size   # vary chunk size, measure throughput
python -m experiments timeout       # vary timeout, measure retransmissions
python -m experiments loss          # vary loss rate, measure goodput
```

CSV output goes to `experiments/results/`. You need enough free UDP ports; the harness picks them dynamically.

---

## Plots

After generating experiment CSVs:

```bash
python -m analysis --results-dir experiments/results --plots-dir analysis/plots
```

This produces PNG charts for throughput, goodput, completion time, and retransmission rate across the experiment parameters.

---

## Dashboard

```bash
streamlit run dashboard/app.py
```

Pick a `transfer_*.json` or `session_*.json` from the logs directory, or upload one directly. The dashboard shows the primary metrics as cards and the raw JSON in an expandable section. It reads finished logs; it is not a live monitor.

---

## Future improvements

A few things we identified but did not have time to finish:

- **Multi-client simulator**: currently the proxy tracks one client at a time (last source address wins). A session table keyed by `(src_ip, src_port)` would fix this.
- **Per-sequence RTT estimates**: the sliding window path uses a fixed timeout for all in-flight packets. A proper RTT estimator (like TCP's EWMA) would make retransmission decisions more accurate.
- **Packaging**: a `pyproject.toml` with a `netprobe` entry point would make installation cleaner.
- **Automated tests**: `pytest` suite for the packet codec and ACK helpers. The codec is pure functions over bytes so it is easy to test in isolation.

---

---

# NetProbe++ — Türkçe

Bilgisayar Ağları dersi için UDP üzerinde güvenilir dosya aktarımı gerçekleştiren bir platform. Amacımız, TCP'nin bizim yerimize ne yaptığını anlamaktı: paket çerçeveleme, onay mekanizması, yeniden iletim, bütünlük kontrolü ve akış denetimi.

Protokolün paket kaybı, gecikme, çoğaltma ve yeniden sıralama altındaki davranışını test etmek için ayrı bir ağ bozucu proxy de ekledik.

---

## Neden böyle tasarladık

UDP bize datagram sınırından başka hiçbir şey vermiyor. Bu yüzden güvenilirlik katmanını kendimiz oluşturduk. Her paket SHA-256 sağlaması taşıyor; metadata paketi de dosyanın tamamının SHA-256 özetini içeriyor. Sunucu son parçayı aldıktan sonra dosyayı yeniden hash'leyip doğruluyor.

Simülatör, client ile server arasında şeffaf bir UDP proxy olarak çalışıyor. NetProbe++ çerçevelerini hiç çözümlemez, sadece ham datagramları iletir. Bu sayede yeni bozucu modlar eklediğimizde codec'e dokunmak gerekmedi.

---

## Özellikler (özet)

- Dört paket tipiyle özel ikili protokol: METADATA, DATA, ACK, FIN
- Stop-and-wait ARQ (varsayılan): yapılandırılabilir zaman aşımı ve yeniden deneme limiti
- DATA fazı için Seçici Tekrar kaydırmalı pencere
- ACK paketlerinde 64-bit SACK bit maskesi
- Her datagram için SHA-256 sağlaması (başlık + veri)
- Transfer tamamlandığında tam dosya SHA-256 bütünlük kontrolü
- Ağ bozucu proxy: kayıp oranı, tek yönlü gecikme aralığı, çoğaltma olasılığı, çift paket yeniden sıralama
- İstemci ve sunucu tarafında JSON oturum logları
- Deney analizi için birleştirilmiş metrik CSV
- Otomatik deney çerçevesi (paket boyutu, zaman aşımı ve kayıp taramaları)
- Matplotlib grafikleri ve Streamlit log görüntüleyici

---

## Kurulum

```bash
git clone https://github.com/mhmdrzanouriyani/netprobe-plus.git
cd netprobe-plus
pip install -r requirements.txt
```

Python 3.10 veya üzeri gereklidir. Her şeyi repo kök dizininden çalıştırın.

---

## Temel Kullanım

```bash
# Terminal A — sunucu
python -m server.server 9000 --output-dir received

# Terminal B — istemci
python -m client.client 127.0.0.1 9000 test_files/sample.txt
```

Sliding window için her iki tarafta da `--mode sliding` kullanın.

---

## Simülatör

```bash
# Terminal A: sunucu (9000)
python -m server.server 9000 --output-dir received

# Terminal B: simülatör (istemciye 9001 portu, sunucuya yönlendirme 9000)
python -m simulator --listen-port 9001 --target-port 9000 \
    --loss-rate 0.05 --delay-min 50 --delay-max 200

# Terminal C: istemci (simülatöre bağlanıyor)
python -m client.client 127.0.0.1 9001 test_files/sample.txt
```

---

## Deneyler, Grafikler, Panel

```bash
# Tüm deney setlerini çalıştır
python -m experiments all

# CSV'lerden grafik üret
python -m analysis --results-dir experiments/results --plots-dir analysis/plots

# Streamlit paneli aç
streamlit run dashboard/app.py
```

---

## Dizin yapısı

| Dizin | İçerik |
|-------|--------|
| `client/` | Gönderici CLI |
| `server/` | Alıcı CLI |
| `common/` | Paylaşılan protokol kodu |
| `simulator/` | UDP bozucu proxy |
| `utils/` | Metrik modeli, CSV yardımcıları |
| `experiments/` | Otomatik deney çerçevesi |
| `analysis/` | Grafik üretici |
| `dashboard/` | Streamlit log görüntüleyici |
| `docs/` | Teknik rapor ve sunum notları |
| `test_files/` | Manuel test için küçük örnek dosyalar |

---

## Gelecek geliştirmeler

- Çoklu istemci simülatörü (şu an "son kaynak adresi" modeli var)
- Dizi başına RTT tahmini (şu an sabit zaman aşımı kullanılıyor)
- `pyproject.toml` ile paketleme ve tekil `netprobe` giriş noktası
- Paket codec'i ve ACK yardımcıları için `pytest` test paketi
