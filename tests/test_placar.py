"""Placar das IAs do War Room com juiz de mentira (não gasta cota nem usa rede).
Rodar: ~/insight360/war-room/.venv/bin/python ~/insight360/war-room/tests/test_placar.py"""
import asyncio, io, json, os, sys, tempfile, time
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


def veredito(letras, tipo="revisao", motivo="ponto concreto", **k):
    v = {"tipo": tipo, "ordem": list(letras), "motivos": {l: motivo for l in letras}, "erros": {}}
    return json.dumps(dict(v, **k), ensure_ascii=False)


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


def ordem(L, *ias, erros=None):
    """Veredito com as IAs da que mais contribuiu pra que menos, já na letra que cada uma tem em L."""
    return json.dumps({"tipo": "risco", "ordem": [L[ia] for ia in ias], "motivos": {L[ia]: f"motivo {i} de {ia}" for i, ia in enumerate(ias, 1)},
                       "erros": {L[ia]: e for ia, e in (erros or {}).items()}})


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
    # a mesma letra na frente nas duas ordens são IAs diferentes: cada uma ganha uma vez, e fica 0,5 pra cada
    assert all(n["pontos"] == 0.5 and sorted(n["ordens"]) == [1, 2] and n["modelo"] == MOD[n["ia"]] and "IA-" not in n["motivo"]
               and n["erros"] == [None, None] for n in p["notas"]) and p["data"], p
    assert len(j.prompts) == 2 and j.cmds[0] == modelos.ROTEADOR and "--safe-mode" in j.cmds[0]
    for corpo in j.prompts:
        assert not any(x in corpo for x in ("Claude", "Grok", "claude", "grok", "REPLICA-SECRETA", "Opus")) and "tarefa de teste" in corpo, corpo
        assert "seguir o uma IA" in corpo and "=== IA-A\n" in corpo and "=== IA-B\n" in corpo
        assert "IA-" not in corpo.split("CONCLUSÃO A QUE")[1].split("PRIMEIRA RESPOSTA")[0], corpo
    assert j.prompts[0].index("sou o IA-") != j.prompts[1].index("sou o IA-"), "a ordem das respostas tem que mudar"

    # 4. a posição vai pra IA certa nas duas ordens; pontos = parte das outras IAs que ficou atrás, na média das duas
    p, erro, _ = avalia(r, ordem(L1, "grok", "claude"), ordem(L2, "grok", "claude", erros={"claude": "IA-%s errou a porta" % L2["claude"]}))
    n = {x["ia"]: x for x in p["notas"]}
    assert [x["ia"] for x in p["notas"]] == ["grok", "claude"], "quem contribuiu mais vem primeiro"
    assert (n["grok"]["pontos"], n["grok"]["ordens"], n["claude"]["pontos"], n["claude"]["ordens"]) == (1, [1, 1], 0, [2, 2]), p
    assert n["grok"]["motivo"] == "motivo 1 de grok" and n["claude"]["erros"] == [None, "Claude errou a porta"] and n["grok"]["erros"] == [None, None], n
    p, erro, _ = avalia(r, ordem(L1, "grok", "claude"), ordem(L2, "claude", "grok"))
    n = {x["ia"]: x for x in p["notas"]}
    assert n["grok"]["pontos"] == n["claude"]["pontos"] == 0.5 and "motivo 1 de grok" in n["grok"]["motivo"] and "motivo 2 de grok" in n["grok"]["motivo"], n
    tres = res(resp("claude"), resp("codex"), resp("grok")); T1, T2 = placar.ordens(["claude", "codex", "grok"], "job-1")
    p, erro, _ = avalia(tres, ordem(T1, "codex", "claude", "grok"), ordem(T2, "codex", "grok", "claude"))
    assert {x["ia"]: (x["pontos"], x["ordens"]) for x in p["notas"]} == {"codex": (1, [1, 1]), "claude": (0.25, [2, 3]), "grok": (0.25, [3, 2])}, p

    # 5. veredito errado tenta mais uma vez; repetiu, fica sem nota
    ruins = ("não é json", veredito("A"), veredito("ABC"), veredito("AB", tipo="outro"), veredito("AB", ordem=["A", "A"]),
             veredito("AB", ordem=["A", "B", "A"]), veredito("AB", ordem="AB"), veredito("AB", ordem=[["A", "B"]]), veredito("AB", ordem=None),
             veredito("AB", motivo=" "), veredito("AB", motivos={"A": "x"}), veredito("AB", motivos=[]), veredito("AB", erros=["A"]),
             veredito("AB", erros={"C": "x"}), veredito("AB", erros={"A": True}), veredito("AB", motivos={"A": True, "B": "x"}), '{"tipo": "risco"}', "[]", "")
    for ruim in ruins:
        p, erro, j = avalia(r, ruim, ruim, "sobra")
        assert p is None and erro and j.falas == ["sobra"], (ruim, p, erro)
        p, erro, j = avalia(r, veredito("AB"), ruim, ruim, "sobra")  # falhou só a segunda ordem: também fica sem nota
        assert p is None and erro and j.falas == ["sobra"], (ruim, p, erro)
        p, erro, j = avalia(r, ruim, veredito("AB"), ruim, veredito("AB"))
        assert p and erro is None and not j.falas, (ruim, erro)
    for vazio in (None, "", " ", "nenhum", "Nenhum erro grave."):  # sem erro grave, o juiz às vezes escreve em vez de omitir
        p, erro, _ = avalia(r, veredito("AB", erros={"A": vazio}), veredito("AB", erros={"B": vazio}))
        assert erro is None and all(n["erros"] == [None, None] for n in p["notas"]), (vazio, erro, p)
    p, erro, _ = avalia(r, veredito("AB", erros={"A": "Nenhum backup foi feito, e a IA diz que foi."}), veredito("AB"))
    assert any("Nenhum backup" in (e or "") for n in p["notas"] for e in n["erros"]), "erro de verdade que começa com Nenhum não pode sumir"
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
        assert set(g) == {"juiz", "tipo", "data", "notas"} and set(g["notas"][0]) == {"ia", "modelo", "pontos", "ordens", "motivo", "erros"}, g
        d = job("j2", r); placar.invoke_agent = Juiz("x", "x")
        assert asyncio.run(placar.registra(M, d)) and not (d / "placar.json").exists() and not list(d.glob("*.tmp"))
        d = job("j3", res(resp("claude"))); placar.invoke_agent = Juiz()
        assert "não entra" in asyncio.run(placar.registra(M, d)) and not (d / "placar.json").exists()

        # 8. a tela mostra as notas no fim, e aguenta arquivo ausente ou quebrado
        guarda, formato.JOBS = formato.JOBS, J
        try:
            pronto = dict(r, status="completed")
            t = formato.texto(pronto, "j1")
            assert "Contribuição" in t and "ponto concreto" in t and t.index("Contribuição") > t.index("Grok diz Y") and "erro grave" not in t, t
            assert "Contribuição" not in formato.texto(pronto, "j2")
            for quebrado in ("{quebrado", '{"juiz": 2, "tipo": "revisao", "notas": [{"ia": "grok", "nota": 2, "motivo": "m"}]}'):  # e nota do juiz antigo
                (J / "j2/placar.json").write_text(quebrado)
                assert "Contribuição" not in formato.texto(pronto, "j2")
            x = lambda ia, o, e: {"ia": ia, "modelo": "m", "pontos": 1, "ordens": o, "motivo": "m", "erros": e}
            (J / "j2/placar.json").write_text(json.dumps({"juiz": 3, "tipo": "risco", "notas": [
                x("grok", [1, 1], [None, None]), x("codex", [2, 3], ["porta trocada", "porta errada"]), x("claude", [3, 2], [None, "talvez"])]}))
            t = formato.texto(pronto, "j2")
            assert "grok: 1º" in t and "codex: 2º e 3º" in t and "claude: 3º e 2º" in t and "Erro grave: porta trocada | na outra ordem: porta errada" in t and "Possível erro grave (só numa das ordens): talvez" in t, t
        finally:
            formato.JOBS = guarda

        # 9. soma: só 90 dias, só o modelo e o juiz de hoje, mínimo de 5 casos no tipo
        with tempfile.TemporaryDirectory() as tmp2:
            J = Path(tmp2)
            n = lambda ia, pts, modelo=None, erros=(None, None): {"ia": ia, "modelo": modelo or MOD[ia], "pontos": pts, "ordens": [1, 1], "motivo": "m", "erros": erros}
            # erro grave só conta quando o juiz apontou nas duas ordens
            for i, (pts, seg, erros) in enumerate(((1, 10, ("x", None)), (0.75, 20, (None, None)), (0.5, 30, (None, "x")), (0, 40, ("x", "y")), (1, 500, (None, None)))):
                job(f"a{i}", res(resp("grok", seg=seg), resp("claude")), notas=[n("grok", pts, erros=erros)] + ([n("claude", 1)] if i < 4 else []))
            job("velho", res(resp("grok"), resp("claude")), dias=91, notas=[n("grok", 0)])
            job("modelo-antigo", res(resp("grok"), resp("claude")), notas=[n("grok", 0, "grok-4.0")])
            job("outro-tipo", res(resp("grok"), resp("claude")), notas=[n("grok", 2)], tipo="risco")
            job("juiz-antigo", res(resp("grok"), resp("claude")), notas=[n("grok", 0)], juiz=placar.JUIZ_VERSAO - 1)
            job("sem-nota", res(resp("grok"), resp("claude")))
            for i, torto in enumerate(([], ["só um"], None)):  # arquivo mexido na mão não vira erro grave
                job(f"torto{i}", res(resp("grok"), resp("claude")), notas=[n("grok", 0, erros=torto)])
            s = placar.soma(M, J)
            assert s["revisao"]["grok"] == {"casos": 5, "pontos": 3.25, "media": 0.65, "erros": 1, "tempo_mediano": 30}, s["revisao"]
            assert s["revisao"]["claude"] == {"casos": 4, "sem_dado": True} and s["risco"]["grok"] == {"casos": 1, "sem_dado": True}, s
            assert s["codigo"]["cursor"] == {"casos": 0, "sem_dado": True} and set(s) == set(placar.TIPOS)
            assert set(s["revisao"]) == {"claude", "codex", "antigravity", "grok", "cursor", "copilot"}, set(s["revisao"])
            t = placar.tabela(s)
            assert "65%" in t and "5 casos" in t and "1 erro grave" in t and "sem dado" in t and "30 s" in t, t

            # 10. ação "placar" do runner
            guarda, runner.JOBS, argv = runner.JOBS, J, sys.argv
            try:
                sys.argv = ["runner.py", "placar", "--texto"]; saida = io.StringIO()
                with redirect_stdout(saida):
                    runner.main()
                x = json.loads(saida.getvalue())
                assert x["ok"] and x["tipos"]["revisao"]["grok"]["pontos"] == 3.25 and "sem dado" in x["texto"], x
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

        # 12. conferido na prática: só IA que respondeu, sempre com prova, e a última palavra vale
        J = Path(tmp)
        d = job("c1", res(resp("claude"), resp("codex"), resp("grok"), resp("cursor", "", error="caiu"))); antes = (d / "result.json").read_bytes()
        prova = "rodei o teste X e a porta era 80"
        for ruim in ((["claude"], [], ""), (["claude"], [], "ok"), ([], [], prova), (["claude"], ["claude"], prova), (["fulano"], [], prova), (["cursor"], [], prova)):
            assert placar.confere(d, *ruim) and not (d / "resultado.json").exists(), ruim
        assert placar.confere(J / "nao-existe", ["claude"], [], prova)
        assert placar.confere(d, ["Claude", " codex "], ["grok"], prova, "teste") is None
        assert placar.confere(d, ["grok"], [], "refiz com outro dado: sk-abcdefghij0123456789 e deu certo") is None
        c = placar.conferidos(d)
        assert {ia: x["acertou"] for ia, x in c.items()} == {"claude": True, "codex": True, "grok": True} and c["claude"]["prova"] == prova, c
        assert "sk-abc" not in (d / "resultado.json").read_text(), "chave na prova tem que sair mascarada"
        assert (d / "resultado.json").stat().st_mode & 0o777 == 0o600 and (d / "result.json").read_bytes() == antes and not list(d.glob("*.tmp"))
        assert len(json.loads((d / "resultado.json").read_text())["registros"]) == 2 and placar.conferidos(J / "j1") == {}
        (J / "j2/resultado.json").write_text("{quebrado")
        assert placar.conferidos(J / "j2") == {} and "ilegível" in placar.confere(J / "j2", ["claude"], [], prova)  # não apaga o que não entende

        # 13. aparece no fim do job; sem registro, a tela lembra de registrar
        guarda, formato.JOBS = formato.JOBS, J
        try:
            t = formato.texto(dict(r, status="completed"), "c1")
            assert "Conferido na prática" in t and "claude: acertou" in t and prova in t and "warroom_resultado" not in t, t
            t = formato.texto(dict(r, status="completed"), "j1")
            assert "Conferido na prática" not in t and 'warroom_resultado(job_id="j1"' in t, t
            assert "warroom_resultado" not in formato.texto(dict(r, status="running"), "j3")
        finally:
            formato.JOBS = guarda

        # 14. soma do conferido: mesmas regras (90 dias, modelo de hoje), separada da ordem do juiz
        with tempfile.TemporaryDirectory() as tmp3:
            J = Path(tmp3)
            for nome, dias, ac, er, modelo in (("a", 0, ["grok"], ["claude"], None), ("b", 0, ["grok"], [], None), ("velho", 91, ["grok"], [], None), ("outro", 0, [], ["grok"], "grok-4.0")):
                x = res(resp("claude"), resp("grok")); x["responses"][1]["model"] = modelo or MOD["grok"]
                assert placar.confere(job(nome, x, dias=dias), ac, er, prova) is None
            q = placar.soma_conferido(M, J)
            assert q["grok"] == {"acertou": 2, "errou": 0} and q["claude"] == {"acertou": 0, "errou": 1} and q["codex"] == {"acertou": 0, "errou": 0}, q
            t = placar.tabela(placar.soma(M, J), q)
            assert "Conferido na prática" in t and "| 2 de 2 |" in t and "| 0 de 1 |" in t, t

            # 15. ação "resultado" do runner: aceita o começo do ID, devolve o motivo do erro, e IA da roda não se avalia
            guarda, argv, ent = runner.JOBS, sys.argv, sys.stdin
            JID = "abcdef12-0000-4000-8000-000000000001"; job(JID, res(resp("claude"), resp("grok")))
            def chama(*args, entrada=""):
                sys.argv = ["runner.py", *args]; sys.stdin = io.StringIO(entrada); saida = io.StringIO()
                with redirect_stdout(saida):
                    runner.main()
                return json.loads(saida.getvalue())
            bom = json.dumps({"acertou": ["grok"], "errou": ["claude"], "prova": prova, "origem": "teste"})
            try:
                runner.JOBS = formato.JOBS = J
                os.environ["WAR_ROOM_AGENT_CLI"] = "grok"
                x = chama("resultado", "abcdef12", entrada=bom)
                assert not x["ok"] and "própri" in x["error"] and not (J / JID / "resultado.json").exists(), x
                del os.environ["WAR_ROOM_AGENT_CLI"]
                x = chama("resultado", "abcdef12", entrada=bom)
                assert x["ok"] and x["job_id"] == JID and "grok: acertou" in x["texto"], x
                for alvo, entrada in (("abcdef12", "não é json"), ("abcdef12", "[]"), ("abcdef12", '{"acertou": ["grok"]}'), ("99999999", bom), ("abcdef12", '{"acertou": "grok", "prova": 5}')):
                    x = chama("resultado", alvo, entrada=entrada)
                    assert x["ok"] is False and x["error"], (alvo, entrada, x)
                assert chama("placar", "--texto")["conferido"]["grok"] == {"acertou": 3, "errou": 0}
            finally:
                os.environ.pop("WAR_ROOM_AGENT_CLI", None)
                runner.JOBS, formato.JOBS, sys.argv, sys.stdin = guarda, guarda, argv, ent
finally:
    placar.invoke_agent = real
print("ok: 15 casos")
