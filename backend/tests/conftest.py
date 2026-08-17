import os

# Settings() (backend/app/config.py) exige essas variaveis; setamos valores
# de teste ANTES de qualquer import de app.* para nao depender de um .env
# real (nem usar credenciais reais em teste). setdefault: se o ambiente ja
# tiver essas vars (CI, etc.), respeita o que ja esta setado.
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("JWT_SECRET", "test-secret-not-for-production")
os.environ.setdefault("FB_DATABASE", "test.fdb")
os.environ.setdefault("FB_USER", "test")
os.environ.setdefault("FB_PASSWORD", "test")
