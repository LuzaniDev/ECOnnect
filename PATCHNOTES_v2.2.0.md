# v2.2.0 — ECOnnect Boletos + Serviço Vigia + Prioridade ao Celular

## Novas Funcionalidades

### 👁️ ECOnnectWatcher — Serviço Vigia de Boletos (Windows/NSSM)
- Novo serviço de Windows **independente do ECOnnect** que vigia a pasta de geração de boletos em tempo real
- Instalado automaticamente junto com o ECOnnect pelo instalador (via NSSM) e inicia junto com o Windows (`SERVICE_AUTO_START`)
- O ECOnnect **não trava mais**: sem prompt de scan no início e sem watcher embutido — o app abre direto e **somente lê** o que o serviço preenche
- Processamento em **pool de threads** (nunca bloqueia nada) e gravação idempotente em `BOLETO_GERADO`
- Log próprio (`watcher.log`) com rotação automática
- O serviço **só vigia arquivos novos**; boletos acumulados continuam sendo processados pelo ECOnnect Inicializador

### 🧾 Suporte a Boletos "Acoplados" (BoletoTemp*.pdf — Sicredi)
- Reconhecimento do novo padrão de boletos gerados pela eCobrança: `BoletoTemp*.pdf` com **múltiplas páginas, 1 boleto por página**
- O serviço e o Inicializador extraem **cada página** separadamente (linha digitável + código de barras + nosso número) e registram **um boleto por parcela** em `BOLETO_GERADO`
- Nosso número normalizado (`26/200485-9` → `262004859`) validado cruzado com o próprio código de barras
- `CAMINHOPDF` mantém o arquivo original (o usuário navega até a página ao abrir)

### 📱 Prioridade ao Celular no Retorno dos Clientes
- Todos os retornos de cliente agora priorizam o **celular** (`FoneCelular` antes do telefone fixo)
- O campo "Celular" aparece preenchido mesmo quando o número só existe no telefone fixo (ou só no celular)
- Aplicado em: tabela de cobrança, clientes agendados, seletor de grupos, detalhe do cliente e placeholders `{{phone}}` / `celular`
- API de clientes passou a retornar também `fone_fixo` e `fone_celular` (origens)

### ✍️ Gravação Inteligente do Telefone no Grupo
- Ao salvar um cliente no grupo, o telefone é gravado **no campo de onde foi puxado** (celular ou fixo)
- Se os dois campos estiverem vazios, **preenche nos dois**
- Se a origem for desconhecida, o sistema casa com o valor atual no banco e prioriza o celular

## Correções de Bugs

### 🔴 Críticos

| Bug | Descrição | Solução |
|---|---|---|
| **App travando** | ECOnnect congelava no início ao processar boletos (scan modal na thread principal) | Scan removido do app; processamento movido para o serviço vigia |
| **BoletoTemp ignorado** | PDFs acoplados da eCobrança não eram registrados (nome não casava com o padrão antigo) | Novo suporte multi-página no serviço e no Inicializador |
| **Celular vazio** | Clientes sem telefone fixo apareciam sem número (SQL priorizava `Fone`) | Prioridade invertida para `FoneCelular` em todos os pontos |

### 🟢 Médios

- Retorno de `list_clientes` e `get_client_pendencias` agora inclui `fone_fixo`/`fone_celular` para decisões de gravação
- `sync_client_to_firebird` grava no campo de origem (não sobrescreve mais o fixo com celular)

## Detalhes Técnicos

### Serviço

```
ECOnnectWatcher
├── watcher/main.py        (sem Qt, sem janela)
├── ECOnnectWatcher.spec   (PyInstaller onefile, sem console)
├── nssm.exe               (empacotado no instalador)
├── Serviço: ECOnnectWatcher
├── Log: {app}\watcher.log (rotacionado)
└── Fonte de pastas: TCOBPARAMETROECOBRANCA.DIRETORIOGERACAOBOLETO
```

### Regra de Gravação do Telefone

```
Se Fone e FoneCelular vazios        → grava nos dois
Se origem conhecida (phone_field)   → grava no campo de origem
Se origem desconhecida              → casa com valor atual no banco; senão FoneCelular
```

### Endpoints

| Método | Rota | Mudança |
|---|---|---|
| `GET` | `/api/client-billing/clientes` | Retorna `fone` (celular) + `fone_fixo` + `fone_celular` |
| `GET` | `/api/client-billing/pendencias/{code}` | Retorna `fone` (celular) + `fone_fixo` + `fone_celular` |

---

**Data:** 05/08/2026
