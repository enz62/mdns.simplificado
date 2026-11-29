#!/usr/bin/env python3
"""
Roda o mDNS REAL (python-zeroconf) nos mesmos cenarios do prototipo.

Coloque este arquivo na mesma pasta de mdns_simples.py. Requer: pip install zeroconf

Teste curto (confira se funciona antes):
    py automatizar_referencia.py --cenarios 2 --repeticoes 1 --duracao 20 --ttl 10 --modo saida

Execucao para o relatorio (uma por cenario e modo, com o Wireshark capturando):
    py automatizar_referencia.py --cenarios 4 --repeticoes 1 --duracao 90 --ttl 30 --modo saida
    py automatizar_referencia.py --cenarios 4 --repeticoes 1 --duracao 90 --ttl 30 --modo abrupta

Cada execucao cria uma pasta propria em resultados_referencia/, com um CSV
por no (refd1.csv, refd2.csv, ...) e um monitor.csv.

Observacao: o python-zeroconf usa por padrao TTL de 120 s (registros de host) e
4500 s (demais registros). Aqui os dois sao ajustados para --ttl (padrao 30 s)
para que a saida abrupta possa ser comparada com o prototipo (TTL de 30 s).
"""
import argparse
import csv
import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

TIPO = "_http._tcp.local."
PREFIXO = "refd"
PASTA = Path(__file__).resolve().parent
ESTE_ARQUIVO = Path(__file__).resolve()


class Registro:
    """CSV com flush a cada evento (mesma ideia do prototipo)."""

    def __init__(self, caminho):
        self._lock = threading.Lock()
        self._arq = open(caminho, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._arq)
        self._w.writerow(["tempo", "evento", "nome", "detalhes"])
        self._arq.flush()

    def escrever(self, evento, nome="", detalhes=""):
        with self._lock:
            self._w.writerow([f"{time.time():.6f}", evento, nome, detalhes])
            self._arq.flush()

    def fechar(self):
        with self._lock:
            self._arq.close()


# ----------------------------------------------------------------- no
def papel_no(args):
    from zeroconf import ServiceInfo, Zeroconf

    log = Registro(args.log)
    ip = args.ip or socket.gethostbyname(socket.gethostname())
    zc = Zeroconf()
    info = ServiceInfo(
        TIPO,
        f"{args.no}.{TIPO}",
        addresses=[socket.inet_aton(ip)],
        port=8000,
        properties={},
        server=f"{args.no}.local.",
        host_ttl=args.ttl,
        other_ttl=args.ttl,
    )
    log.escrever("INICIO", args.no, ip)
    zc.register_service(info)  # inclui sondagem de nome e anuncios do mDNS real
    log.escrever("REGISTRADO", args.no)
    time.sleep(args.duracao)

    if args.modo == "saida":
        log.escrever("GOODBYE_ENVIADO", args.no)
        zc.unregister_service(info)  # envia registros com TTL zero
        zc.close()
        log.fechar()
    else:
        log.escrever("MORTE_ABRUPTA", args.no)
        log.fechar()
        os._exit(0)  # sem goodbye, como no prototipo


# ------------------------------------------------------------ monitor
def papel_monitor(args):
    from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

    log = Registro(args.log)

    class Ouvinte(ServiceListener):
        @staticmethod
        def _nome(n):
            return n.replace("." + TIPO, "")

        def add_service(self, zc, t, n):
            if n.startswith(PREFIXO):
                log.escrever("DESCOBERTO", self._nome(n))

        def remove_service(self, zc, t, n):
            if n.startswith(PREFIXO):
                log.escrever("REMOVIDO", self._nome(n))

        def update_service(self, zc, t, n):
            pass

    zc = Zeroconf()
    log.escrever("INICIO", "monitor")
    ServiceBrowser(zc, TIPO, Ouvinte())
    time.sleep(args.sair_apos)
    zc.close()
    log.escrever("FIM", "monitor")
    log.fechar()


# ----------------------------------------------------------- lancador
def iniciar(comando, caminho_console):
    console = open(caminho_console, "w", encoding="utf-8")
    proc = subprocess.Popen(comando, cwd=PASTA, stdout=console, stderr=subprocess.STDOUT)
    return proc, console


def encerrar(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def executar(n, rep, args, pasta_lote):
    pasta = pasta_lote / f"dispositivos_{n}" / f"execucao_{rep:02d}"
    pasta.mkdir(parents=True, exist_ok=False)
    margem = 10
    duracao_monitor = args.duracao + (n - 1) * args.intervalo_inicio + margem
    if args.modo == "abrupta":
        # o monitor precisa esperar a expiracao do TTL depois da queda
        duracao_monitor += 2 * args.ttl

    procs, consoles = [], []
    try:
        mon, c = iniciar(
            [sys.executable, str(ESTE_ARQUIVO), "--papel", "monitor",
             "--sair-apos", str(duracao_monitor), "--log", str(pasta / "monitor.csv")],
            pasta / "monitor_console.txt")
        procs.append(mon); consoles.append(c)
        time.sleep(args.espera_monitor)
        if mon.poll() is not None:
            raise RuntimeError("Monitor encerrou cedo. Veja monitor_console.txt")

        for i in range(1, n + 1):
            nome = f"{PREFIXO}{i}"
            cmd = [sys.executable, str(ESTE_ARQUIVO), "--papel", "no",
                   "--no", nome, "--ttl", str(args.ttl), "--duracao", str(args.duracao),
                   "--modo", "saida" if args.modo == "saida" else "abrupta",
                   "--log", str(pasta / f"{nome}.csv")]
            if args.ip:
                cmd += ["--ip", args.ip]
            p, c = iniciar(cmd, pasta / f"{nome}_console.txt")
            procs.append(p); consoles.append(c)
            if i < n:
                time.sleep(args.intervalo_inicio)

        limite = args.duracao + 40
        for i, p in enumerate(procs[1:], start=1):
            try:
                cod = p.wait(timeout=limite)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"{PREFIXO}{i} nao terminou no tempo esperado")
            if cod != 0:
                raise RuntimeError(f"{PREFIXO}{i} terminou com codigo {cod}. Veja o console.")
        cod = mon.wait(timeout=duracao_monitor + 30)
        if cod != 0:
            raise RuntimeError(f"Monitor terminou com codigo {cod}. Veja monitor_console.txt")

        (pasta / "configuracao.json").write_text(json.dumps({
            "implementacao": "python-zeroconf (mDNS real)",
            "dispositivos": n, "execucao": rep, "modo_saida": args.modo,
            "ttl_segundos": args.ttl, "duracao_dispositivos_segundos": args.duracao,
            "intervalo_inicio_segundos": args.intervalo_inicio,
            "duracao_monitor_segundos": duracao_monitor, "python": sys.version,
        }, indent=4, ensure_ascii=False), encoding="utf-8")
        print(f"  Concluido: {pasta}")
    finally:
        for p in procs:
            encerrar(p)
        for c in consoles:
            c.close()


def lancador(args):
    ident = datetime.now().strftime("%Y%m%d_%H%M%S")
    pasta_lote = PASTA / "resultados_referencia" / f"lote_{ident}"
    pasta_lote.mkdir(parents=True, exist_ok=False)
    ip = args.ip or socket.gethostbyname(socket.gethostname())
    print(f"Modo: {args.modo} | cenarios: {args.cenarios} | repeticoes: {args.repeticoes}")
    print(f"Duracao: {args.duracao} s | TTL: {args.ttl} s | IP dos nos: {ip}")
    if ip.startswith("127."):
        print("AVISO: IP 127.x.x.x. Passe --ip com o IP da sua rede (ex.: --ip 192.168.0.17).")
    print(f"Resultados: {pasta_lote}\n")
    falhas = []
    for n in args.cenarios:
        for rep in range(1, args.repeticoes + 1):
            print(f"[{n} dispositivos, execucao {rep}/{args.repeticoes}] ...")
            try:
                executar(n, rep, args, pasta_lote)
            except Exception as erro:
                falhas.append((n, rep, str(erro)))
                print(f"  FALHOU: {erro}")
    print("\n=== Fim ===")
    if falhas:
        for n, rep, e in falhas:
            print(f"- {n} dispositivos, execucao {rep}: {e}")
        return 1
    print(f"Tudo certo. Resultados em: {pasta_lote}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Roda o mDNS real nos cenarios do prototipo.")
    ap.add_argument("--papel", choices=["lancador", "no", "monitor"], default="lancador")
    ap.add_argument("--cenarios", nargs="+", type=int, choices=[2, 4, 8], default=[2, 4, 8])
    ap.add_argument("--repeticoes", type=int, default=1)
    ap.add_argument("--duracao", type=int, default=90)
    ap.add_argument("--ttl", type=int, default=30)
    ap.add_argument("--modo", choices=["saida", "abrupta"], default="saida")
    ap.add_argument("--espera-monitor", type=float, default=1.5)
    ap.add_argument("--intervalo-inicio", type=float, default=0.5)
    ap.add_argument("--ip", default=None)
    # usados internamente pelos papeis "no" e "monitor"
    ap.add_argument("--no")
    ap.add_argument("--log")
    ap.add_argument("--sair-apos", type=float)
    args = ap.parse_args()
    if args.papel == "no":
        papel_no(args)
        return 0
    if args.papel == "monitor":
        papel_monitor(args)
        return 0
    return lancador(args)


if __name__ == "__main__":
    raise SystemExit(main())
