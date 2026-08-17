import threading

import fdb


def fb_connect_timeout(dsn: str, user: str, password: str, charset: str = "WIN1252", timeout: int = 10):
    """Conecta ao Firebird com um limite de tempo.

    fdb.connect() e sincrono e pode ficar pendurado indefinidamente se o
    servidor estiver lento/inacessivel. Roda a conexao numa thread daemon
    separada e desiste apos `timeout` segundos, para nao travar quem chamou.
    """
    conn = [None]
    exc = [None]
    done = threading.Event()

    def _do():
        try:
            conn[0] = fdb.connect(dsn=dsn, user=user, password=password, charset=charset)
        except Exception as e:
            exc[0] = e
        finally:
            done.set()

    threading.Thread(target=_do, daemon=True).start()
    if not done.wait(timeout=timeout):
        raise TimeoutError(f"Tempo limite excedido ({timeout}s) ao conectar ao Firebird")
    if exc[0]:
        raise exc[0]
    return conn[0]
