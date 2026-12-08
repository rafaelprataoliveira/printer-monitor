# Printer Monitor

Painel web para monitorar o parque de impressoras de uma empresa: contador de páginas, toner e consumíveis, erros do visor, alertas por e-mail, relatórios e uma **Visão 3D** da sala com todas as impressoras ao vivo.

![Visão 3D: as impressoras agrupadas em ilhas por setor](docs/screenshots/01-visao-3d-geral.jpg)

> Todas as telas deste repositório usam **dados fictícios** (impressoras, setores, IPs `10.0.x.y` e números de série `DEMO-…` inventados).

## O problema

Num parque com dezenas de impressoras, a T.I. costuma descobrir que o toner acabou quando alguém reclama, e o contador mensal para o fornecedor é anotado à mão, impressora por impressora. Erros como papel atolado ou porta aberta passam horas sem ninguém ver.

O Printer Monitor lê as impressoras sozinho pela rede, mostra tudo num painel e avisa antes de o problema parar alguém.

## Recursos

### Visão 3D (destaque)

![Visão 3D animada](docs/screenshots/visao-3d.gif)

- Sala em **Three.js** com uma ilha por setor. As impressoras são modeladas em código, sem nenhum arquivo 3D externo: bordas arredondadas, plástico com reflexo do ambiente e multifuncionais com scanner.
- Cada impressora tem uma **telinha com o nível de toner** e um anel colorido no chão (ok / atenção / baixo / crítico).
- **Folhas saem da impressora** enquanto ela imprime: o contador é lido por SNMP a cada minuto.
- **Alerta crítico**, por erro no visor ou toner crítico: um feixe de luz vermelho pulsa sobre a impressora.
- **Clique numa impressora**: a câmera vai até ela, a porta abre e mostra o cartucho. O painel lateral traz o toner, a previsão de término, os outros consumíveis (cilindro, fusor, kit de manutenção), o contador, o IP e o número de série, além de um botão para ler a impressora na hora.
- **Modo TV**: tela cheia em que a câmera visita sozinha cada impressora em alerta, para deixar num monitor da T.I.
- Tema claro e escuro.

| Detalhe de uma impressora | Outro ângulo, com dois alertas críticos |
|---|---|
| ![Detalhe](docs/screenshots/02-visao-3d-detalhe.jpg) | ![Ângulo](docs/screenshots/03-visao-3d-angulo.jpg) |

### Coleta

- **SNMP v1 implementado à mão** (só `socket`, sem biblioteca externa) sobre a Printer-MIB (RFC 3805):
  - contador e situação **a cada minuto**;
  - toner e consumíveis **a cada hora**.
- **Coleta pela página web** com Playwright e BeautifulSoup, como reserva para os modelos sem SNMP.
- Tarefas agendadas do Windows (`configurar_tarefas.ps1`): coleta às 08h e 17h, backup diário do banco e o painel subindo com o Windows.

### Toner e consumíveis

- **Estimativa do %** entre as leituras de 10 em 10% que alguns modelos informam, calculada pelas páginas impressas e pelo rendimento do cartucho.
- **Previsão de dias até acabar**, pelo ritmo de impressão.
- **Detecção automática de troca de toner** quando o nível sobe 30 pontos ou mais. A troca também pode ser registrada à mão.
- **Sugestão de pedido** ao fornecedor, agrupada por modelo.

### Alertas e ocorrências

- **E-mail** quando o toner fica baixo (≤ 20%) ou crítico (≤ 10%), um aviso por cartucho. Há também um resumo semanal e um relatório mensal para o fornecedor, com CSV anexo.
- **Ocorrências**: as mensagens do visor ("Papel atolado", "Bandeja 1 vazia", "Porta aberta"…) são agrupadas por tipo de problema. O relatório mostra o que mais acontece, onde, quando e por quanto tempo, com exportação em CSV e PDF.
- **Bipe e sino** em todas as páginas quando há um erro crítico acontecendo agora.

### Painel

| Dashboard | Impressoras |
|---|---|
| ![Dashboard](docs/screenshots/04-dashboard.jpg) | ![Impressoras](docs/screenshots/05-impressoras.jpg) |

| Consumíveis | Ocorrências |
|---|---|
| ![Consumíveis](docs/screenshots/06-consumiveis.jpg) | ![Ocorrências](docs/screenshots/08-ocorrencias.jpg) |

![Relatório de páginas por setor](docs/screenshots/07-relatorios.jpg)

## Stack

- **Backend:** Python 3.13, Flask, Waitress e SQLite em modo WAL.
- **Coleta:** SNMP v1 próprio (Printer-MIB e Host-Resources-MIB), Playwright e BeautifulSoup.
- **Frontend:** Jinja2, CSS próprio com tema claro e escuro, Chart.js e **Three.js** (OrbitControls, CSS2DRenderer, RoomEnvironment).
- **Segurança:** login com senha em hash (Werkzeug), token CSRF em todo POST, cookie de sessão HttpOnly/SameSite e chave de sessão gerada na primeira execução, fora do código.
- **Testes:** pytest.

## Arquitetura

```
app.py                    rotas Flask (painel, relatórios, API da Visão 3D)
database.py               SQLite: impressoras, histórico de contador, toner, trocas,
                          consumíveis, ocorrências, usuários
services/
  snmp.py                 cliente SNMP v1 (BER/ASN.1 à mão), consumíveis e estado
  monitor_consumiveis.py  thread em segundo plano: contador/situação a cada 1 min,
                          consumíveis a cada 1 h; estado ao vivo da Visão 3D
  coletor.py              coleta pela página web da impressora (Playwright)
  impressoras.py          "Atualizar" / "Atualizar todas" pela página web
  alertas_toner.py        níveis, previsão, sugestão de pedido e e-mails (SMTP)
  ocorrencias.py          classifica os erros do visor e monta o relatório
templates/                páginas Jinja2 (visao_3d.html é a Visão 3D)
static/js/visao3d.js      a cena 3D (Three.js)
coletar_agora.py          coleta agendada + alertas por e-mail
backup.py                 backup do banco (API de backup do SQLite), guarda 30 dias
configurar_tarefas.ps1    registra as tarefas agendadas no Windows
```

```
 impressoras ──SNMP (1 min / 1 h)──► monitor_consumiveis ─┐
      │                                                  ├─► SQLite ──► Flask ──► painel / Visão 3D
      └──página web (08h/17h)──► coletor (Playwright) ───┘                └──► e-mails (SMTP)
```

## Como rodar

```bash
python -m venv venv
venv\Scripts\activate            # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
playwright install chromium      # só para a coleta pela página web

python app.py                    # http://localhost:5000  (porta: variável PORTA)
```

No primeiro acesso entre com **`admin` / `admin123`** e troque a senha em *Minha Conta*. Para cadastrar uma impressora, use **Nova Impressora** e informe o nome, o setor e o IP. As leituras por SNMP começam sozinhas: a comunidade padrão é `public` e pode ser trocada em `services/snmp.py`.

Os alertas por e-mail são opcionais. Para ativá-los:

```bash
copy config_email.exemplo.json config_email.json   # preencha o SMTP e os destinatários
python testar_email.py
```

Testes:

```bash
pip install pytest
pytest
```

## English summary

**Printer Monitor** is a Flask + SQLite web dashboard for monitoring a company's printer fleet. It reads every printer over the network with a hand-written **SNMP v1 client** (Printer-MIB, no external libraries), with Playwright web scraping as a fallback.

- **Counters and toner:** tracks page counters and toner and other consumables, estimates toner between coarse 10% readings, predicts days until empty, detects cartridge swaps automatically and suggests what to order from the supplier.
- **Alerts and incidents:** emails at low and critical toner, plus weekly and monthly reports. Front-panel errors (paper jam, door open…) are grouped into an incident report with CSV export.
- **3D View (the highlight):** a **Three.js** room with one island per department. Every printer is modelled procedurally in code. It shows its toner on a tiny screen, ejects sheets while it is printing and gets a pulsing red beam on critical alerts. Clicking a printer opens its door to show the cartridge, and a **TV mode** cycles the camera through printers that need attention.

All screenshots use fictitious data.

## Licença

[MIT](LICENSE) © 2026 Rafael Prata
