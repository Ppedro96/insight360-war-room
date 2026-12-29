"""Placar das IAs do War Room com juiz de mentira (não gasta cota nem usa rede).
Rodar: ~/insight360/war-room/.venv/bin/python ~/insight360/war-room/tests/test_placar.py"""
import asyncio, io, json, sys, tempfile, time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
RUNNER = Path.home() / ".local/lib/openclaw-delegate"
if not (RUNNER / "runner.py").exists():
    print("pulado: este teste precisa do runner do War Room, que fica fora deste repositório")
    sys.exit(0)
sys.path.insert(0, str(RUNNER))
import runner
from war_room import formato, modelos, placar

M = runner.bridge()
MOD = {k: modelos.exibe(p) for k, p in M.personas.items()}
SINT = "RECOMENDAÇÃO: seguir o Grok\nCONSENSO: Claude e Grok concordam\nDIVERGÊNCIA: nenhuma\nCONFERIR ANTES: nada"


def resp(ia, texto="texto", seg=10.0, **k):
    return dict({"agent": ia, "model": MOD[ia], "text": texto, "error": None, "duration_seconds": seg}, **k)


def res(*rs, sintese=SINT):
    return {"route": [r["agent"] for r in rs], "sintese": sintese, "responses": list(rs)}


def veredito(letras, tipo="revisao", nota=1, motivo="ponto concreto"):
    return json.dumps({"tipo": tipo, "notas": {l: {"nota": nota, "motivo": motivo} for l in letras}}, ensure_ascii=False)


class Juiz:
    def __init__(self, *falas):
        self.falas, self.prompts, self.cmds = list(falas), [], []

    async def __call__(self, persona, prompt, **k):
        self.prompts.append(prompt); self.cmds.append(persona.cmd)
        x = self.falas.pop(0)
        return x if isinstance(x, tuple) else (x, 3.0, None)


def avalia(r, *falas, job="job-1"):
    j = placar.invoke_agent = Juiz(*falas)
    return *asyncio.run(placar.avalia(M, "tarefa de teste", r, job)), j


def notas(L, **por_ia):
    """Veredito com a nota de cada IA, já na letra que ela tem na ordem L."""
    return json.dumps({"tipo": "risco", "notas": {L[ia]: {"nota": n, "motivo": f"motivo {n} de {ia}"} for ia, n in por_ia.items()}})


real = placar.invoke_agent
try:
    # 1. nomes viram letras, sem estragar produto, caminho nem o codec Opus
    L = {"claude": "A", "grok": "B", "codex": "C", "antigravity": "D"}
    for bruto, limpo in (
            ("Claude e Grok concordam; o do Codex caiu.", "IA-A e IA-B concordam; o do IA-C caiu."),
            ("**Grok:** sim (Claude). Grok/Codex é", "**IA-B:** sim (IA-A). IA-B/IA-C é"),
            ("Gemini/Antigravity faz e o Opus 5.5 fecha", "IA-D/IA-D faz e o IA-A fecha"),
            ("@hand-off @grok atacar", "@hand-off @IA-B atacar"),
            ("áudio em Opus 16 kbps", "áudio em Opus 16 kbps"),
            ("Claude Desktop, Claude Code e Codex CLI", "Claude Desktop, Claude Code e Codex CLI"),
            ("~/.claude/settings.json e `claude_memoria`", "~/.claude/settings.json e `claude_memoria`"),
            ("o Cursor do banco", "o Cursor do banco")):  # o Cursor não está neste job
        assert placar.sem_nome(bruto, L) == limpo, (bruto, placar.sem_nome(bruto, L))
    assert placar.com_nome("IA-B viu antes da IA-A", L) == "Grok viu antes da Claude"

    # 2. duas ordens por job, embaralhadas e repetíveis; na segunda todas as letras trocam
    ias = ["claude", "codex", "grok"]
    assert placar.ordens(ias, "job-1") == placar.ordens(ias, "job-1") and len(placar.ordens(ias, "job-1")) == 2
    assert len({tuple(sorted(placar.ordens(ias, f"job-{i}")[0].items())) for i in range(40)}) == 6
    for i in range(20):
        for g in (ias, ["claude", "grok"]):
            um, dois = placar.ordens(g, f"job-{i}")
            assert sorted(um.values()) == sorted(dois.values()) == list("ABC")[:len(g)] and all(um[x] != dois[x] for x in g), (um, dois)
    L1, L2 = placar.ordens(["claude", "grok"], "job-1")

    # a conclusão chega ao juiz sem dizer de quem é cada ideia
    assert placar.sem_credito("O argumento do Grok é mais forte que o do Claude. Claude Code fica.", ["claude", "grok"]) == \
        "O argumento do uma IA é mais forte que o do uma IA. Claude Code fica."

    # 3. nota boa de primeira; o juiz não vê nome nem réplica, e o comando é o do roteador
    r = res(resp("claude", "sou o Claude e digo X", replica="REPLICA-SECRETA"), resp("grok", "Grok diz Y"))
    bom = "```json\n" + veredito("AB", motivo="IA-A achou o furo") + "\n```"
    p, erro, j = avalia(r, bom, bom)
    assert erro is None and p["tipo"] == "revisao" and p["juiz"] == placar.JUIZ_VERSAO and [n["ia"] for n in p["notas"]] == ["claude", "grok"], (p, erro)
    assert all(n["nota"] == 1 and n["ordens"] == [1, 1] and n["modelo"] == MOD[n["ia"]] and "IA-" not in n["motivo"] for n in p["notas"]) and p["data"], p
    assert len(j.prompts) == 2 and j.cmds[0] == modelos.ROTEADOR and "--safe-mode" in j.cmds[0]
    for corpo in j.prompts:
        assert not any(x in corpo for x in ("Claude", "Grok", "claude", "grok", "REPLICA-SECRETA", "Opus")) and "tarefa de teste" in corpo, corpo
        assert "seguir o uma IA" in corpo and "=== IA-A\n" in corpo and "=== IA-B\n" in corpo
        assert "IA-" not in corpo.split("CONCLUSÃO A QUE")[1].split("PRIMEIRA RESPOSTA")[0], corpo
    assert j.prompts[0].index("sou o IA-") != j.prompts[1].index("sou o IA-"), "a ordem das respostas tem que mudar"

    # 4. a nota vai pra IA certa nas duas ordens, e o resultado é a média
    p, erro, _ = avalia(r, notas(L1, claude=0, grok=2), notas(L2, claude=1, grok=2))
    n = {x["ia"]: x for x in p["notas"]}
    assert (n["claude"]["nota"], n["claude"]["ordens"], n["grok"]["nota"], n["grok"]["ordens"]) == (0.5, [0, 1], 2, [2, 2]), p
    assert "motivo 0 de claude" in n["claude"]["motivo"] and "motivo 1 de claude" in n["claude"]["motivo"], n
    assert n["grok"]["motivo"] == "motivo 2 de grok" and type(n["grok"]["nota"]) is int, n

    # 5. veredito errado tenta mais uma vez; repetiu, fica sem nota
    ruins = ("não é json", veredito("A"), veredito("ABC"), veredito("AB", tipo="outro"), veredito("AB", nota=3), veredito("AB", nota=True),
             veredito("AB", nota="2"), veredito("AB", motivo=" "), '{"tipo": "risco", "notas": []}', "[]", "")
    for ruim in ruins:
        p, erro, j = avalia(r, ruim, ruim, "sobra")
        assert p is None and erro and j.falas == ["sobra"], (ruim, p, erro)
        p, erro, j = avalia(r, veredito("AB"), ruim, ruim, "sobra")  # falhou só a segunda ordem: também fica sem nota
        assert p is None and erro and j.falas == ["sobra"], (ruim, p, erro)
        p, erro, j = avalia(r, ruim, veredito("AB"), ruim, veredito("AB"))
        assert p and erro is None and not j.falas, (ruim, erro)
    p, erro, j = avalia(r, ("", 180.0, "timeout 180s"), "sobra")  # erro do CLI não repete
    assert p is None and "timeout" in erro and j.falas == ["sobra"]

    # 6. quem entra: 2 respostas válidas ou mais, com conclusão que presta; Fable e OpenCode de fora
    assert [x["agent"] for x in placar.participantes(r)] == ["claude", "grok"]
    assert placar.participantes(res(resp("claude"))) == []
    assert placar.participantes(res(resp("claude"), resp("grok", "", error="caiu"))) == []
    assert placar.participantes(res(resp("claude"), resp("fable"))) == [] and placar.participantes(res(resp("codex"), resp("opencode"))) == []
    assert placar.participantes(res(resp("claude"), resp("grok"), sintese="")) == []
    assert placar.participantes(res(resp("claude"), resp("grok"), sintese='<invoke name="Bash">')) == []

    with tempfile.TemporaryDirectory() as tmp:
        J = Path(tmp)

        def job(nome, r, dias=0, notas=None, tipo="revisao", juiz=placar.JUIZ_VERSAO):
            d = J / nome; d.mkdir()
            (d / "task.txt").write_text("tarefa de teste"); (d / "result.json").write_text(json.dumps(r))
            (d / "meta.json").write_text(json.dumps({"target": "warroom", "created_at": time.time() - dias * 86400}))
            if notas:
                (d / "placar.json").write_text(json.dumps({"juiz": juiz, "tipo": tipo, "data": "x", "notas": notas}))
            return d

        # 7. grava placar.json sem tocar no result.json; já tem nota, não chama o juiz de novo
        d = job("j1", r); antes = (d / "result.json").read_bytes()
        j = placar.invoke_agent = Juiz(veredito("AB"), veredito("AB"), "sobra")
        assert asyncio.run(placar.registra(M, d)) is None and asyncio.run(placar.registra(M, d)) is None and j.falas == ["sobra"]
        assert (d / "result.json").read_bytes() == antes and (d / "placar.json").stat().st_mode & 0o777 == 0o600
        g = json.loads((d / "placar.json").read_text())
        assert set(g) == {"juiz", "tipo", "data", "notas"} and set(g["notas"][0]) == {"ia", "modelo", "nota", "ordens", "motivo"}, g
        d = job("j2", r); placar.invoke_agent = Juiz("x", "x")
        assert asyncio.run(placar.registra(M, d)) and not (d / "placar.json").exists() and not list(d.glob("*.tmp"))
        d = job("j3", res(resp("claude"))); placar.invoke_agent = Juiz()
        assert "não entra" in asyncio.run(placar.registra(M, d)) and not (d / "placar.json").exists()

        # 8. a tela mostra as notas no fim, e aguenta arquivo ausente ou quebrado
        guarda, formato.JOBS = formato.JOBS, J
        try:
            pronto = dict(r, status="completed")
            t = formato.texto(pronto, "j1")
            assert "Notas" in t and "ponto concreto" in t and t.index("Notas") > t.index("Grok diz Y"), t
            assert "Notas" not in formato.texto(pronto, "j2")
            (J / "j2/placar.json").write_text("{quebrado")
            assert "Notas" not in formato.texto(pronto, "j2")
        finally:
            formato.JOBS = guarda

        # 9. soma: só 90 dias, só o modelo e o juiz de hoje, mínimo de 5 casos no tipo
        with tempfile.TemporaryDirectory() as tmp2:
            J = Path(tmp2)
            n = lambda ia, nota, modelo=None: {"ia": ia, "modelo": modelo or MOD[ia], "nota": nota, "motivo": "m"}
            for i, (nota, seg) in enumerate(((2, 10), (1.5, 20), (1, 30), (0, 40), (2, 500))):
                job(f"a{i}", res(resp("grok", seg=seg), resp("claude")), notas=[n("grok", nota)] + ([n("claude", 1)] if i < 4 else []))
            job("velho", res(resp("grok"), resp("claude")), dias=91, notas=[n("grok", 0)])
            job("modelo-antigo", res(resp("grok"), resp("claude")), notas=[n("grok", 0, "grok-4.0")])
            job("outro-tipo", res(resp("grok"), resp("claude")), notas=[n("grok", 2)], tipo="risco")
            job("juiz-antigo", res(resp("grok"), resp("claude")), notas=[n("grok", 0)], juiz=placar.JUIZ_VERSAO - 1)
            job("sem-nota", res(resp("grok"), resp("claude")))
            s = placar.soma(M, J)
            assert s["revisao"]["grok"] == {"casos": 5, "pontos": 6.5, "media": 1.3, "tempo_mediano": 30}, s["revisao"]
            assert s["revisao"]["claude"] == {"casos": 4, "sem_dado": True} and s["risco"]["grok"] == {"casos": 1, "sem_dado": True}, s
            assert s["codigo"]["cursor"] == {"casos": 0, "sem_dado": True} and set(s) == set(placar.TIPOS)
            assert set(s["revisao"]) == {"claude", "codex", "antigravity", "grok", "cursor", "copilot"}, set(s["revisao"])
            t = placar.tabela(s)
            assert "1,30" in t and "5 casos" in t and "6,5 pts" in t and "sem dado" in t and "30 s" in t, t

            # 10. ação "placar" do runner
            guarda, runner.JOBS, argv = runner.JOBS, J, sys.argv
            try:
                sys.argv = ["runner.py", "placar", "--texto"]; saida = io.StringIO()
                with redirect_stdout(saida):
                    runner.main()
                x = json.loads(saida.getvalue())
                assert x["ok"] and x["tipos"]["revisao"]["grok"]["pontos"] == 6.5 and "sem dado" in x["texto"], x
            finally:
                runner.JOBS, sys.argv = guarda, argv

            # 11. job novo: a nota vem depois do result.json e do aviso, e falha na nota não estraga o job
            ordem, guardas = [], (runner.JOBS, runner.execute, runner.notify_completion, placar.registra, sys.argv)
            JID = "12345678-0000-4000-8000-00000000000"

            async def executa(alvo, tarefa, opts=None):
                return dict(EXEC)

            def avisa(jobid):
                ordem.append("aviso"); return {"ok": True}

            async def anota(m, pasta):
                ordem.append("nota" if (pasta / "result.json").exists() else "cedo demais")
                if QUEBRA:
                    raise RuntimeError("juiz caiu")

            try:
                runner.JOBS, runner.execute, runner.notify_completion, placar.registra = J, executa, avisa, anota
                for i, (EXEC, QUEBRA, espera) in enumerate((
                        (dict(r, ok=True), False, ["aviso", "nota"]), (dict(r, ok=True), True, ["aviso", "nota"]),
                        ({"ok": True, "route": ["codex"], "responses": [resp("codex")]}, False, ["aviso"]))):
                    ordem.clear(); d = J / f"{JID}{i}"; d.mkdir()
                    (d / "task.txt").write_text("t"); (d / "meta.json").write_text(json.dumps({"target": "warroom", "notify": True}))
                    sys.argv = ["runner.py", "worker", d.name]
                    with redirect_stderr(io.StringIO()):
                        runner.main()
                    assert ordem == espera and json.loads((d / "result.json").read_text())["status"] == "completed", (i, ordem)
            finally:
                runner.JOBS, runner.execute, runner.notify_completion, placar.registra, sys.argv = guardas
finally:
    placar.invoke_agent = real
print("ok: 11 casos")
