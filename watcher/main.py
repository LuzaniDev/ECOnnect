import os
import re
import sys
import time
import threading
from datetime import datetime
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from frontend.app.services.boleto_pdf import (
    _extrair_boletos_por_pagina,
    _extrair_linha_do_texto,
    _linha_para_barcode,
    normalizar_nosso,
)

_FILENAME_REGEX = re.compile(r"^(.+?)(\d[\d_]*)_(\d+)\.pdf$")

_LOG_PATH = None


def _log(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
    try:
        with open(str(_LOG_PATH), "a", encoding="utf-8") as f:
            f.write(f"{ts} [{level}] watcher: {msg}\n")
            f.flush()
    except Exception:
        pass


def _resolve_env_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / ".env"
    for cand in (Path(__file__).parent.parent / "backend" / ".env",
                 Path(__file__).parent.parent / ".env"):
        if cand.exists():
            return cand
    return Path(__file__).parent.parent / "backend" / ".env"


def _read_env() -> dict:
    vals = {}
    env_path = _resolve_env_path()
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, _, v = line.partition("=")
                vals[k.strip()] = v.strip()
    return vals


def _diretorio_valido(p: str) -> bool:
    if not p or not p.strip():
        return False
    p = p.strip()
    if not (p.startswith("\\\\") or (p[0].isalpha() and p[1:3] == ":\\")):
        return False
    return os.path.isdir(p)


class _BoletoHandler(FileSystemEventHandler):
    def __init__(self, submit):
        super().__init__()
        self._submit = submit

    def on_created(self, event):
        if event.is_directory:
            return
        if not event.src_path.lower().endswith(".pdf"):
            return
        self._submit(event.src_path)


class WatcherService:
    def __init__(self, dsn: str, user: str, password: str):
        self._dsn = dsn.replace("/", "\\")
        self._user = user
        self._password = password
        self._observer = Observer()
        self._executor = None
        self._dirs = set()
        self._configs = []
        self._stop_event = threading.Event()
        self._thread = None

    # ── Firebird ──────────────────────────────────────────────────

    def _connect(self):
        import fdb
        return fdb.connect(
            dsn=self._dsn,
            user=self._user,
            password=self._password,
            charset="WIN1252",
        )

    def _ensure_table(self):
        fb = self._connect()
        try:
            cur = fb.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM RDB$RELATIONS WHERE RDB$RELATION_NAME = 'BOLETO_GERADO'")
            if cur.fetchone()[0] == 0:
                cur.execute("""CREATE TABLE BOLETO_GERADO (
                    EMPRESA         VARCHAR(10) NOT NULL,
                    PORTADOR        VARCHAR(10) NOT NULL,
                    NOSSONUMERO     VARCHAR(30) NOT NULL,
                    IDPARCELA       INTEGER,
                    NUMEROBOLETO    VARCHAR(30),
                    CODIGOBARRAS    VARCHAR(44),
                    LINHADIGITAVEL  VARCHAR(60),
                    CAMINHOPDF      VARCHAR(500),
                    DATAGERACAO     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (EMPRESA, PORTADOR, NOSSONUMERO))""")
                fb.commit()
                _log("Tabela BOLETO_GERADO criada")
        finally:
            fb.close()

    def _load_configs(self):
        fb = self._connect()
        try:
            cur = fb.cursor()
            cur.execute("""
                SELECT EMPRESA, PORTADOR, DIRETORIOGERACAOBOLETO, PREFIXONOMENCLATURA
                FROM TCOBPARAMETROECOBRANCA
                WHERE DIRETORIOGERACAOBOLETO IS NOT NULL
                  AND PREFIXONOMENCLATURA IS NOT NULL""")
            rows = cur.fetchall()
            fb.commit()
        finally:
            fb.close()
        configs = []
        for r in rows:
            diretorio = str(r[2] or "").strip()
            if _diretorio_valido(diretorio):
                configs.append({
                    "empresa": str(r[0] or "").strip(),
                    "portador": str(r[1] or "").strip(),
                    "diretorio": diretorio,
                    "prefixo": str(r[3] or "").strip(),
                })
        return configs

    def _resync_dirs(self):
        novos = {c["diretorio"] for c in self._configs}
        for d in novos - self._dirs:
            self._observer.schedule(_BoletoHandler(self._submit_file), d, recursive=True)
            _log(f"Vigiando diretorio: {d}")
        self._dirs = novos

    # ── Processamento ─────────────────────────────────────────────

    def _registrar_boleto(self, empresa, portador, nosso, id_parcela, num_boleto,
                          codigo_barras, linha, caminho):
        fb = self._connect()
        try:
            cur = fb.cursor()
            cur.execute(
                "DELETE FROM BOLETO_GERADO WHERE EMPRESA = ? AND PORTADOR = ? AND NOSSONUMERO = ?",
                (empresa, portador, nosso))
            cur.execute(
                "INSERT INTO BOLETO_GERADO "
                "(EMPRESA, PORTADOR, NOSSONUMERO, IDPARCELA, NUMEROBOLETO, "
                " CODIGOBARRAS, LINHADIGITAVEL, CAMINHOPDF, DATAGERACAO) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (empresa, portador, nosso, id_parcela, num_boleto,
                 codigo_barras, linha, caminho, datetime.now()))
            fb.commit()
            return True
        except Exception as e:
            _log(f"Erro ao registrar boleto {empresa}/{portador}/{nosso}: {e}", "ERROR")
            return False
        finally:
            fb.close()

    def _lookup_trec_por_nosso(self, nosso):
        fb = self._connect()
        try:
            cur = fb.cursor()
            cur.execute(
                "SELECT EMPRESA, PORTADOR, IDTRECPARCELA, NUMEROBOLETO "
                "FROM TRECBOLETO WHERE NOSSONUMERO = ?",
                (nosso,))
            return cur.fetchone()
        except Exception:
            return None
        finally:
            fb.close()

    def _lookup_trec(self, empresa, portador, nosso):
        fb = self._connect()
        try:
            cur = fb.cursor()
            cur.execute(
                "SELECT FIRST 1 IDTRECPARCELA, NUMEROBOLETO "
                "FROM TRECBOLETO "
                "WHERE EMPRESA = ? AND PORTADOR = ? AND NOSSONUMERO = ?",
                (empresa, portador, nosso))
            return cur.fetchone()
        except Exception:
            return None
        finally:
            fb.close()

    def _processar_multi(self, caminho):
        nome = os.path.basename(caminho)
        try:
            boletos = _extrair_boletos_por_pagina(caminho)
        except Exception as e:
            _log(f"Erro ao ler {nome}: {e}", "ERROR")
            return
        if not boletos:
            _log(f"{nome}: nenhuma linha digitavel encontrada", "WARNING")
            return
        ok = 0
        for b in boletos:
            nosso = b.get("nosso")
            if not nosso:
                continue
            info = self._lookup_trec_por_nosso(nosso)
            if not info:
                _log(f"{nome} pag.{b['pagina'] + 1}: sem vinculo TRECBOLETO para {nosso}", "WARNING")
                continue
            empresa, portador, id_parcela, num_boleto = info
            if self._registrar_boleto(empresa, portador, nosso, id_parcela, num_boleto,
                                      b["barcode"], b["linha"], caminho):
                ok += 1
        if ok:
            _log(f"{nome}: {ok} boleto(s) registrado(s)")

    def _processar_unico(self, caminho):
        nome = os.path.basename(caminho)
        m = _FILENAME_REGEX.match(nome)
        if not m:
            return
        prefixo, num_boleto_raw, nosso = m.groups()
        try:
            import fitz
            doc = fitz.open(caminho)
            texto = doc[0].get_text()
            doc.close()
        except Exception:
            return
        linha = _extrair_linha_do_texto(texto)
        if not linha:
            return
        bc = _linha_para_barcode(linha)
        if not bc:
            return
        for c in self._configs:
            if c["prefixo"] != prefixo:
                continue
            info = self._lookup_trec(c["empresa"], c["portador"], nosso)
            if not info:
                continue
            id_parcela, num_boleto = info
            self._registrar_boleto(c["empresa"], c["portador"], nosso, id_parcela,
                                   num_boleto, bc, linha, caminho)
            return

    def _submit_file(self, caminho):
        if self._executor is None:
            return
        self._executor.submit(self._process_file, caminho)

    def _process_file(self, caminho):
        nome = os.path.basename(caminho)
        try:
            if nome.lower().startswith("boletotemp"):
                self._processar_multi(caminho)
            else:
                self._processar_unico(caminho)
        except Exception as e:
            _log(f"Falha ao processar {nome}: {e}", "ERROR")

    # ── Ciclo de vida ─────────────────────────────────────────────

    def start(self):
        _log("Servico ECOnnectWatcher iniciando...")
        self._ensure_table()
        self._configs = self._load_configs()
        _log(f"{len(self._configs)} configs de boleto carregadas")
        from concurrent.futures import ThreadPoolExecutor
        self._executor = ThreadPoolExecutor(max_workers=4)
        self._resync_dirs()
        self._observer.start()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        _log("Servico ECOnnectWatcher em execucao (somente arquivos novos)")

    def _run_loop(self):
        while not self._stop_event.is_set():
            time.sleep(300)
            try:
                self._configs = self._load_configs()
                self._resync_dirs()
            except Exception as e:
                _log(f"Erro ao recarregar configs: {e}", "ERROR")

    def stop(self):
        self._stop_event.set()
        try:
            self._observer.stop()
            self._observer.join(timeout=5)
        except Exception:
            pass
        if self._executor:
            self._executor.shutdown(wait=False)
        _log("Servico ECOnnectWatcher encerrado")


def main():
    global _LOG_PATH
    if getattr(sys, "frozen", False):
        _LOG_PATH = Path(sys.executable).parent / "watcher.log"
    else:
        _LOG_PATH = Path(__file__).parent.parent / "watcher.log"

    env = _read_env()
    dsn = env.get("FB_DATABASE", "").strip()
    user = env.get("FB_USER", "").strip()
    password = env.get("FB_PASSWORD", "").strip()
    if not dsn or not user or not password:
        _log("Env invalido: FB_DATABASE/FB_USER/FB_PASSWORD obrigatorios", "CRITICAL")
        return 1

    service = WatcherService(dsn, user, password)
    try:
        service.start()
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
