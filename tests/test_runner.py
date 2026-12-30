"""Runner do War Room depois de queda de luz (arquivo vazio) e em conversa longa. IAs de mentira, sem cota nem rede.
Rodar: ~/insight360/war-room/.venv/bin/python ~/insight360/war-room/tests/test_runner.py"""
import asyncio, io, json, os, sys, tempfile, time, uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
RUNNER = Path.home() / ".local/lib/openclaw-delegate"
if not (RUNNER / "runner.py").exists():
    print("pulado: este teste precisa do runner do War Room, que fica fora deste repositório")
    sys.exit(0)
sys.path.insert(0, str(RUNNER))
import runner
from war_room import conversa, formato, placar
from war_room.orchestrator import ChatMessage

REAL = runner.bridge()
SINT = "RECOMENDAÇÃO: x\nIMPASSE: não"


def chama(*args, entrada=""):
    guarda, sys.argv, sys.stdin = (sys.argv, sys.stdin), ["runner.py", *args], io.StringIO(entrada)
    saida = io.StringIO()
    try:
        with redirect_stdout(saida):
            runner.main()
        return json.loads(saida.getvalue())
    finally:
        sys.argv, sys.stdin = guarda


class Processo:
    pid = 1


def novo(J, dias=0, **arquivos):
    d = J / str(uuid.uuid4()); d.mkdir()
    base = {"meta": {"target": "warroom", "created_at": time.time() - dias * 86400, "task_sha256": "x"}, "task": "tarefa"}
    for nome, v in dict(base, **arquivos).items():
        (d / ("task.txt" if nome == "task" else f"{nome}.json")).write_text(v if isinstance(v, str) else json.dumps(v))
    return d


guardas = (runner.JOBS, conversa.JOBS, formato.JOBS, runner.subprocess.Popen, runner.bridge, runner.memoria_ctx, runner.revisao, conversa.invoke_agent,
           runner.execute, conversa.salva, placar.registra)
try:
    with tempfile.TemporaryDirectory() as tmp:
        runner.JOBS = conversa.JOBS = formato.JOBS = J = Path(tmp)
        runner.subprocess.Popen = lambda *a, **k: Processo()

        # 1. arquivo vazio ou pela metade em qualquer job não impede pergunta nova
        for i, ruim in enumerate(("", '{"target": "warr', "[]", "null")):
            novo(J, meta=ruim); novo(J, progress=ruim); novo(J, result=ruim)
            x = chama("start", "warroom", entrada=f"pergunta nova {i}")
            assert x["ok"] and x["status"] == "started", (ruim, x)
            assert json.loads((J / x["job_id"] / "meta.json").read_text())["pid"] == 1
            assert (J / x["job_id"] / "task.txt").read_text() == f"pergunta nova {i}" and not list((J / x["job_id"]).glob("*.tmp"))
        (J / "solto.txt").write_text("x"); (J / "pasta-sem-meta").mkdir()
        assert chama("start", "warroom", entrada="outra pergunta")["ok"]

        # 2. o status do job estragado explica o que houve, em vez de cair
        for ruim in ("", '{"ok": tr', "[]"):
            x = chama("status", novo(J, result=ruim).name, "--texto")
            assert x["ok"] is False and x["status"] == "unknown" and "result.json" in x["error"] and x["error"] in x["texto"], x
            x = chama("status", novo(J, meta=ruim).name, "--texto")
            assert x["ok"] is False and x["status"] == "unknown" and "meta.json" in x["error"], x
            x = chama("status", novo(J, progress=ruim).name)
            assert x["status"] == "unknown" and x["job_id"], x  # sem pid gravado: segue a regra que já existia
        # resultado perdido: devolve as respostas que o progresso guardou, e a mesma tarefa não roda de novo sozinha
        d = chama("start", "warroom", entrada="tarefa com efeito")["job_id"]
        (J / d / "result.json").write_text(""); (J / d / "progress.json").write_text(json.dumps({"responses": [{"agent": "codex", "text": "resposta salva"}]}))
        x = chama("status", d, "--texto")
        assert x["responses"][0]["text"] == "resposta salva" and "resposta salva" in x["texto"] and x["status"] == "unknown", x
        x = chama("start", "warroom", entrada="tarefa com efeito")
        assert x["reused"] and x["job_id"] == d, x
        bom = novo(J, dias=-1, result={"ok": True, "status": "completed", "responses": []})
        assert chama("status", "latest")["status"] == "completed", "o mais recente é o bom"

        # 3. "continua:" do Telegram pula job estragado e acha o último bom
        novo(J, dias=-3, meta="", result={"ok": True})
        novo(J, meta={"target": "warroom", "notify": True, "created_at": time.time() + 3 * 86400}, result="")
        tg = novo(J, dias=-2, meta={"target": "warroom", "notify": True, "created_at": time.time() + 2 * 86400}, result={"ok": True, "responses": []})
        x = chama("start", "warroom", "--notify", entrada="continua: e agora?")
        assert json.loads((J / x["job_id"] / "meta.json").read_text())["opts"]["continua"] == tg.name, x

        # 4. aviso com arquivo vazio não é reenviado
        d = novo(J); (d / "notification.json").write_text("")
        x = runner.notify_completion(d.name)
        assert x["reused"] and x["stage"] == "delivery_uncertain", x

        # 5. o worker grava o resultado inteiro ou nada
        async def executa(alvo, tarefa, opts=None):
            return {"ok": True, "responses": []}
        runner.execute = executa
        d = novo(J); chama_worker = ["worker", d.name]
        with redirect_stderr(io.StringIO()):
            guarda, sys.argv = sys.argv, ["runner.py", *chama_worker]
            runner.main(); sys.argv = guarda
        assert json.loads((d / "result.json").read_text())["status"] == "completed" and not list(d.glob("*.tmp"))
        runner.execute = guardas[8]
        os.environ.pop("OPENCLAW_DELEGATE_PROGRESS", None)  # o worker deixa ligado, e a pasta daqui já vai sumir

    # 6. conversa longa: a pergunta nova chega inteira em toda etapa, e quem cede é o histórico mais antigo
    with tempfile.TemporaryDirectory() as tmp:
        runner.JOBS = conversa.JOBS = J = Path(tmp)
        TODAS = ["claude", "codex", "grok"]

        def corrente(sintese, n=3, ias=TODAS, tam=6500):
            ant = None
            for i in range(n):
                r = {"route": ias, "responses": [{"agent": k, "text": f"resposta {i} de {k} " + "ç" * tam, "error": None} for k in ias]}
                if sintese:
                    r["sintese"] = f"RECOMENDAÇÃO: conclusão {i} " + "y" * 6000
                ant = novo(J, task=f"pergunta antiga {i} " + "x" * 4000, meta={"created_at": time.time(), "opts": {"continua": ant}}, result=r).name
            return ant

        class Falso:
            def __init__(self):
                self.personas, self.sem, self.vistos = REAL.personas, asyncio.Semaphore(3), []

            async def fan_out(self, targets, sender, message, ctx="", on_event_factory=None):
                for k in targets:
                    self.vistos.append(("primeira", message)); yield ChatMessage(sender=k, text=f"primeira de {k}", duration=1.0)

            async def call_one(self, key, sender, message, ctx="", on_event=None):
                self.vistos.append(("fecho" if "feche a sua parte" in message else "desempate" if "encerrar um impasse" in message else "réplica", message))
                return ChatMessage(sender=key, text="ok", duration=1.0)

            def post(self, msg):
                pass

        async def nada(*a):
            return ""

        async def sem_revisao(*a):
            return None

        for sintese in (False, True):
            ant = corrente(sintese)
            for tam in (50, 9000, 20000, 23900, 29000, 39000, 60000):
                m = Falso(); runner.bridge, runner.memoria_ctx, runner.revisao = (lambda: m), nada, sem_revisao
                fila = ["RECOMENDAÇÃO: x\nIMPASSE: sim | ponto", "RECOMENDAÇÃO: y"]

                async def sint(persona, prompt, **k):
                    m.vistos.append(("síntese", prompt)); return fila.pop(0), 1.0, None
                conversa.invoke_agent = sint
                r = asyncio.run(runner.execute("warroom", "INICIO-NOVA " + "q" * tam + " FIM-NOVA", {"memoria": False, "continua": ant}))
                assert r["ok"] and {e for e, _ in m.vistos} == {"primeira", "réplica", "síntese", "desempate", "fecho"}, r
                for etapa, msg in m.vistos:
                    assert "INICIO-NOVA " in msg and " FIM-NOVA" in msg, (sintese, tam, etapa)
                    assert "q" * min(tam, 19000 if etapa == "fecho" else 26000) in msg, ("a pergunta cabe, então vai inteira; se não cabe, cede só o meio", tam, etapa)
                    assert "q" * tam in msg or tam > 29000, (tam, etapa)
                    assert "Autorização dada antes não vale agora" in msg or tam > 20000, (tam, etapa)
                    if tam <= 20000 or etapa == "primeira":
                        assert ("conclusão 2 " if sintese else "resposta 2 de") in msg, ("o histórico mais novo tem prioridade", sintese, tam, etapa)
        txt, _, erro = conversa.continuacao(REAL, corrente(False, 1, ["claude", "codex", "grok", "antigravity", "cursor", "copilot"]), teto=15000)
        assert erro is None and len(txt.encode()) <= 15000 and all(f"resposta 0 de {k}" in txt for k in ("claude", "copilot")), "com 6 IAs, todas cedem um pouco"
        cita = "INICIO " + "a" * 50000 + conversa._NOVA + "b" * 5000 + " FIM"  # pergunta comum que cita o separador não é continuação
        c = conversa.corta_tarefa(cita, 40000); assert c.startswith("INICIO") and c.endswith(" FIM") and "cortado no meio" in c
        curto = corrente(True, 2, tam=100); assert conversa.continuacao(REAL, curto)[0].count("PERGUNTA:") == 2, "o que cabe vai inteiro"

    # 7. a tela diz quando a conclusão não foi pra memória
    async def quebra(*a, **k):
        raise RuntimeError("qdrant fora")

    async def salvou(*a, **k):
        return "id-teste"
    async def nao_confirmou(*a, **k):
        return False
    for memoria, salva, espera, fila in ((False, salvou, "opção de teste", [SINT]), (True, quebra, "RuntimeError", [SINT]), (True, salvou, None, [SINT]),
                                         (True, nao_confirmou, "não confirmou", [SINT]), (True, salvou, "prévia", ["RECOMENDAÇÃO: x\nIMPASSE: sim | p", "", ""])):
        class M(Falso):
            async def route_message(self, prompt, ctx=""):
                return ["claude", "codex"], "teste"
        m = M(); runner.bridge = lambda: m; conversa.salva = salva

        async def sint(persona, prompt, **k):
            return fila.pop(0), 1.0, None
        conversa.invoke_agent = sint
        with redirect_stderr(io.StringIO()):
            r = asyncio.run(runner.execute("warroom", "t", {"memoria": memoria}))
        t = formato.texto(dict(r, status="completed"), "j")
        assert (espera is None and "não foi pra memória" not in t and r["sintese_memoria"] == "id-teste") or (espera and "não foi pra memória" in t and espera in t), (memoria, t)
finally:
    (runner.JOBS, conversa.JOBS, formato.JOBS, runner.subprocess.Popen, runner.bridge, runner.memoria_ctx, runner.revisao, conversa.invoke_agent,
     runner.execute, conversa.salva, placar.registra) = guardas
print("ok: 7 casos")
