"""Fluxo da conversa do War Room com IAs de mentira (não gasta cota nem usa rede).
Rodar: ~/insight360/war-room/.venv/bin/python ~/insight360/war-room/tests/test_conversa.py"""
import asyncio, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
RUNNER = Path.home() / ".local/lib/openclaw-delegate"
if not (RUNNER / "runner.py").exists():
    print("pulado: este teste precisa do runner do War Room, que fica fora deste repositório")
    sys.exit(0)
sys.path.insert(0, str(RUNNER))
import runner
from war_room import conversa, formato, modelos
from war_room.orchestrator import ChatMessage

REAL = runner.bridge()


class Falso:
    def __init__(self, rota, fable_erro=None, bola=""):
        self.personas, self.sem, self.chamadas = REAL.personas, asyncio.Semaphore(3), []
        self.rota, self.fable_erro, self.bola = rota, fable_erro, bola

    async def route_message(self, prompt, ctx=""):
        return list(self.rota), "teste"

    def fan_out_targets(self):
        return REAL.fan_out_targets()

    async def fan_out(self, targets, sender, message, ctx="", on_event_factory=None):
        for i, k in enumerate(targets):
            yield ChatMessage(sender=k, text=f"primeira de {k}" + (self.bola if i == 0 else ""), duration=1.0)

    async def call_one(self, key, sender, message, ctx="", on_event=None):
        tipo = ("replica" if "RODADA DE RÉPLICA" in message else "fecho" if "feche a sua parte" in message
                else "desempate" if "encerrar um impasse" in message else "bola" if "passou a bola" in message else "outro")
        self.chamadas.append((key, tipo))
        if key == "fable" and self.fable_erro:
            return ChatMessage(sender=key, text="", duration=1.0, error=self.fable_erro)
        return ChatMessage(sender=key, text=f"{tipo} de {key}", duration=1.0)

    def post(self, msg):
        pass


def roda(alvo, sinteses, rota=("claude", "codex"), opts=None, **k):
    m, fila = Falso(rota, **k), list(sinteses)

    async def sintetizador(persona, prompt, **kw):
        x = fila.pop(0)
        return x if isinstance(x, tuple) else (x, 2.0, None)

    async def sem_memoria(task):
        return ""

    async def sem_revisao(*a):
        return None

    runner.bridge, runner.memoria_ctx, runner.revisao, conversa.invoke_agent = (lambda: m), sem_memoria, sem_revisao, sintetizador
    r = asyncio.run(runner.execute(alvo, "tarefa de teste", dict({"memoria": False}, **(opts or {}))))
    return r, m.chamadas, fila


S1 = ("RECOMENDAÇÃO: provisória\nCONSENSO: nada\nDIVERGÊNCIA: Claude quer 0, Codex quer 1\nCONFERIR ANTES: nada\n\n"
      "**IMPASSE:** sim | o contador começa em 0 ou em 1")
S2 = "RECOMENDAÇÃO: começa em 0\nDECIDIDO PELO FABLE: 0\nCONSENSO: nada\nDIVERGÊNCIA: nenhuma\nCONFERIR ANTES: nada"

# 1. impasse: o Fable decide, a decisão volta pra roda e o Opus refaz a conclusão
r, ch, fila = roda("warroom", [S1, S2])
assert r["impasse"] == "o contador começa em 0 ou em 1", r.get("impasse")
assert r["fable"]["text"] == "desempate de fable" and r["fechos"] == 2, r
assert r["sintese"].startswith("RECOMENDAÇÃO: começa em 0") and "IMPASSE" not in r["sintese"] and "provisória" in r["sintese_previa"]
assert [c[1] for c in ch] == ["replica", "replica", "desempate", "fecho", "fecho"] and ch[2][0] == "fable", ch
assert all(x.get("fecho") for x in r["responses"]) and r["ok"] and not fila
t = formato.texto(dict(r, status="completed"), "job-teste")
assert "Impasse decidido pelo Fable" in t and "depois do desempate do Fable" in t and "Fecho de codex" in t, t

# 2. sem impasse: o Fable não é chamado
r, ch, _ = roda("warroom", ["RECOMENDAÇÃO: ok\nDIVERGÊNCIA: nenhuma\nIMPASSE: não"])
assert "impasse" not in r and "fable" not in r and r["sintese"] == "RECOMENDAÇÃO: ok\nDIVERGÊNCIA: nenhuma", r
assert [c[1] for c in ch] == ["replica", "replica"], ch

# 3. o Fable falha: fica a síntese do Opus e o impasse aparece
r, ch, _ = roda("warroom", [S1], fable_erro="exit 1: Not signed in")
assert r["impasse"] and r["fable"]["error"] and "fechos" not in r and "provisória" in r["sintese"] and "sintese_previa" not in r, r
assert "Impasse sem desempate" in formato.texto(dict(r, status="completed"), "j")

# 4. modo direto: sem réplica nem síntese
r, ch, _ = roda("warroom", [], opts={"modo": "direto"})
assert ch == [] and "sintese" not in r, (ch, r)

# 5. uma IA só, pelo nome: sem réplica
r, ch, _ = roda("warroom:codex", [])
assert ch == [] and "sintese" not in r and len(r["responses"]) == 1

# 6. opencode sozinho: sem conversa
r, ch, _ = roda("warroom", [], rota=("opencode",))
assert ch == [] and r["route"] == ["opencode"], (ch, r)

# 7. passagem de bola: só a primeira é atendida
r, ch, _ = roda("warroom:codex", [], bola="\n@hand-off @grok conferir risco\n@hand-off @cursor revisar")
assert r["handoff"]["para"] == "grok" and ch == [("grok", "bola")], (r.get("handoff"), ch)

# 7b. o Grok responde e as outras leem e criticam, mas ele não faz réplica; a síntese é avisada de que silêncio não é concordância
SIM = "RECOMENDAÇÃO: ok\nIMPASSE: não"
for rota, quem in ((("claude", "grok"), {"claude"}), (("grok", "claude", "codex"), {"claude", "codex"})):
    r, ch, _ = roda("warroom", [SIM], rota=rota)
    g = next(x for x in r["responses"] if x["agent"] == "grok")
    assert set(ch) == {(k, "replica") for k in quem} and len(ch) == len(quem) and r["replicas"] == len(quem) and r["sintese"], (rota, ch, r)
    assert g["text"] and "replica" not in g and "replica_erro" not in g, g
    d = conversa._discussao(REAL, r["responses"], 50000)
    assert "Grok: não entra na réplica" in d and "Claude: não entra" not in d and "primeira de grok" in d and "replica de claude" in d, d
assert "não entra na réplica" not in conversa._discussao(REAL, [{"agent": "codex", "text": "x", "replica_erro": "timeout"}], 5000)
r, ch, _ = roda("warroom", [S1, S2], rota=("claude", "grok"))  # se travar, ele ainda fecha a parte dele depois do Fable
assert ("grok", "fecho") in ch and ("grok", "replica") not in ch, ch

# 8. leitura da linha IMPASSE
for bruto, espera in (("x\nIMPASSE: não", None), ("x\nIMPASSE: Não.", None), ("x\n**IMPASSE**: sim — ponto A", "ponto A"),
                      ("x\nIMPASSE: sim", "as IAs não fecharam uma posição comum"), ("x sem linha", None)):
    limpo, p = conversa.impasse(bruto)
    assert p == espera and "IMPASSE" not in limpo, (bruto, p, limpo)

# 9. ID de job pelo começo: resolve quando só um job começa assim
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    guarda, runner.JOBS = runner.JOBS, Path(tmp)
    try:
        for n in ("aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000002", "bbbbbbbb-0000-4000-8000-000000000003"):
            (Path(tmp) / n).mkdir()
        assert runner.acha_job("bbbbbbbb") == "bbbbbbbb-0000-4000-8000-000000000003"
        assert runner.acha_job("BBBBBBBB-0000-4000-8000-000000000003") == "bbbbbbbb-0000-4000-8000-000000000003"
        for ruim in ("aaaaaaaa", "cccccccc", "xyz", "", "../etc"):
            try:
                runner.acha_job(ruim)
            except ValueError:
                continue
            raise AssertionError(ruim)
    finally:
        runner.JOBS = guarda
# 10 a 15. validação da síntese: saída ruim tenta de novo, e se repetir vira erro sem chegar na memória
BOA = "RECOMENDAÇÃO: ok\nCONSENSO: nada\nDIVERGÊNCIA: nenhuma\nCONFERIR ANTES: nada\nIMPASSE: não"
RUIM = '<invoke name="Bash">\n<parameter name="command">ls</parameter>\n</invoke>'
salvos, salva_real = [], conversa.salva


async def salva_falsa(task, txt, rota, job, fable=False):
    salvos.append(txt)
    return "id-teste"


conversa.salva = salva_falsa
GRAVA = {"memoria": True}
try:
    # 10. saída boa passa de primeira e vai pra memória, com ou sem negrito no título
    for boa in (BOA, BOA.replace("RECOMENDAÇÃO:", "**RECOMENDAÇÃO:**"), "## " + BOA):
        salvos.clear()
        r, ch, fila = roda("warroom", [boa, "sobra"], opts=GRAVA)
        assert "sintese_erro" not in r and fila == ["sobra"] and salvos == [r["sintese"]] and r["sintese_memoria"] == "id-teste", (r, fila)

    # 11. saída ruim duas vezes: erro, nada na memória, respostas das IAs preservadas e aviso na tela
    for ruim in (RUIM, BOA + "\n" + RUIM, "<function_calls>\n" + BOA, BOA + '\n<parameter name="x">', "Vou conferir o código antes.", ""):
        salvos.clear()
        r, ch, fila = roda("warroom", [ruim, ruim, "sobra"], opts=GRAVA)
        assert "sintese" not in r and "sintese_memoria" not in r and salvos == [] and fila == ["sobra"], (ruim, r, salvos, fila)
        assert r["sintese_erro"].startswith("conclusão não saiu") and "<invoke" not in str(r) and r["ok"], (ruim, r)
        t = formato.texto(dict(r, status="completed"), "job-teste")
        assert "Conclusão não saiu" in t and all(f"primeira de {k}" in t and f"replica de {k}" in t for k in ("claude", "codex")), t

    # 12. segunda tentativa boa vale, somando o tempo das duas
    salvos.clear()
    r, ch, fila = roda("warroom", [RUIM, BOA], opts=GRAVA)
    assert r["sintese"].startswith("RECOMENDAÇÃO: ok") and "sintese_erro" not in r and salvos == [r["sintese"]] and r["sintese_segundos"] == 4.0, r

    # 13. síntese final ruim duas vezes: fica a prévia, e ela não vai pra memória como decisão do Fable
    salvos.clear()
    r, ch, fila = roda("warroom", [S1, RUIM, RUIM], opts=GRAVA)
    assert "provisória" in r["sintese"] and "sintese_previa" not in r and salvos == [] and not fila, (r, salvos, fila)
    assert r["sintese_final_erro"].startswith("conclusão não saiu") and r["fable"]["text"] == "desempate de fable", r
    t = formato.texto(dict(r, status="completed"), "job-teste")
    assert "onclusão não saiu" in t and "provisória" in t and "primeira de codex" in t and "desempate de fable" in t, t

    # 14. síntese final boa na segunda tentativa
    salvos.clear()
    r, ch, fila = roda("warroom", [S1, RUIM, S2], opts=GRAVA)
    assert r["sintese"].startswith("RECOMENDAÇÃO: começa em 0") and salvos == [r["sintese"]] and "sintese_final_erro" not in r, r

    # 15. erro do próprio CLI (timeout, login) não repete: o adapter já refaz o que é passageiro
    salvos.clear()
    r, ch, fila = roda("warroom", [("", 400.0, "timeout 400s"), "sobra"], opts=GRAVA)
    assert "timeout 400s" in r["sintese_erro"] and "sintese" not in r and salvos == [] and fila == ["sobra"], (r, fila)
finally:
    conversa.salva = salva_real

# 16. roteador e sintetizador sem as customizações da máquina e sem ferramenta; os prompts avisam isso
for cmd, esforco in ((modelos.ROTEADOR, "low"), (modelos.SINTETIZADOR, "high")):
    assert "--safe-mode" in cmd and cmd[cmd.index("--tools") + 1] == "" and cmd[-2:] == ["--effort", esforco], cmd
for pr in (conversa.SINTESE, conversa.SINTESE_FINAL):
    assert "não tem ferramenta" in pr and "comece a resposta direto em RECOMENDAÇÃO" in pr, pr
# 17. conclusão longa na memória: corta por seção, com RECOMENDAÇÃO e CONFERIR ANTES inteiras
def bloco(titulo, linhas):
    return titulo + "\n" + "\n".join(f"- {titulo.strip('*: ').lower()} {i} " + "x" * 80 for i in range(linhas))


def monta(rec, con, div, conf, fable=0):
    ps = [bloco("**RECOMENDAÇÃO:**", rec)] + ([bloco("**DECIDIDO PELO FABLE:**", fable)] if fable else [])
    return "\n\n".join(ps + [bloco("**CONSENSO:**", con), bloco("**DIVERGÊNCIA:**", div), bloco("**CONFERIR ANTES:**", conf)])


gravado = []


async def memoria_falsa(**k):
    gravado.append(k)
    return {"id": "id-teste"}


from war_room import qdrant
qdrant_real, qdrant.memoria_salvar = qdrant.memoria_salvar, memoria_falsa
JOB = "12345678-0000-4000-8000-000000000001"


def grava(txt, tarefa="tarefa de teste"):
    gravado.clear()
    assert asyncio.run(conversa.salva(tarefa, txt, ["claude", "codex"], JOB)) == "id-teste"
    return gravado[0]["conteudo"]


try:
    curta = monta(3, 3, 3, 3)
    assert grava(curta).endswith(curta), "conclusão que cabe vai inteira"

    longa = monta(10, 14, 14, 8)
    c = grava(longa, "t" * 400)
    assert len(c) <= 3800 and bloco("**RECOMENDAÇÃO:**", 10) in c and bloco("**CONFERIR ANTES:**", 8) in c, c
    assert "**CONSENSO:**" in c and "**DIVERGÊNCIA:**" in c and "- consenso 0 " in c and "- divergência 0 " in c, c
    assert c.count("[...cortado]") == 2 and f"result.json do job {JOB}" in c.splitlines()[-1], c

    c = grava(monta(8, 14, 14, 8, fable=5))
    assert len(c) <= 3800 and bloco("**DECIDIDO PELO FABLE:**", 5) in c and bloco("**CONFERIR ANTES:**", 8) in c, c

    for n in range(1500, 2300, 7):  # seção curta não cede, e o que falta sai da outra, nunca da recomendação
        rec, conf = bloco("**RECOMENDAÇÃO:**", 12), bloco("**CONFERIR ANTES:**", 8)
        c = grava(f"{rec}\n\n**CONSENSO:** {('ponto ' * 500)[:n].strip()}\n\n**DIVERGÊNCIA:** nenhuma\n\n{conf}")
        assert len(c) <= 3800 and rec in c and conf in c and "**DIVERGÊNCIA:** nenhuma" in c and (n < 1700 or "[...cortado]" in c), (n, c)

    c = grava(monta(40, 10, 10, 12))  # nem tirando consenso e divergência cabe: encolhe a recomendação, não o CONFERIR
    assert len(c) <= 3800 and "- recomendação 0 " in c and bloco("**CONFERIR ANTES:**", 12) in c, c

    c = grava(monta(5, 5, 5, 60))  # o CONFERIR sozinho não cabe
    assert len(c) <= 3800 and all(t in c for t in ("**RECOMENDAÇÃO:**", "**CONFERIR ANTES:**", "- conferir antes 0 ")) and "result.json do job" in c, c

    c = grava("RECOMENDAÇÃO fora do formato " + "y " * 4000)
    assert len(c) <= 3800 and "result.json do job" in c, c
finally:
    qdrant.memoria_salvar = qdrant_real
print("ok: 18 casos")
