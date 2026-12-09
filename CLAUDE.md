# DeckTools

Plugin do Decky Loader (Steam Deck / SteamOS) que gerencia biblioteca de jogos, manifests e a configuração do SLSsteam direto no Game Mode.

## Stack

- **Backend**: Python 3.11+ async, **somente stdlib** (roda dentro do Decky Loader, como root)
- **Frontend**: TypeScript + React 18 com `@decky/ui` / `@decky/api`, bundle via `@decky/rollup`
- **Pacotes**: pnpm
- **Testes**: só os módulos puros têm testes (`tests/`, `unittest` da stdlib); o resto é build + compilação + teste manual no Deck

## Comandos

```bash
pnpm install
pnpm run build                                  # bundle -> dist/
pnpm run watch                                  # modo watch
npx tsc --noEmit                                # typecheck do frontend
python -m py_compile main.py backend/*.py       # sanidade do backend
python -m unittest discover -s tests            # testes (lógica pura + I/O com HTTP falso)
bash deploy.sh                                  # copia p/ o Deck via SSH + reinicia o Decky
```

**Verificação obrigatória antes de concluir uma mudança:** `pnpm run build` **e** `python -m py_compile` nos arquivos tocados, mais `python -m unittest discover -s tests` se tocar em módulo testado. Os testes cobrem só lógica pura — se a mudança for de comportamento, diga explicitamente ao usuário que ela precisa ser testada em um Deck real (ou Bazzite).

## Estrutura

```
main.py              Entrypoint do plugin — classe Plugin, ~84 métodos async expostos ao frontend
backend/             Toda a lógica (stdlib pura)
  paths.py           Detecção de Steam/SLSsteam/ACCELA + injeção do SLSsteam no steam.sh
  downloads.py       Manifests, depots, DepotDownloaderMod, reparo de ACF  (maior arquivo)
  smart_merge.py     Merge multi-fonte de .lua/.manifest (puro, sem I/O; testado em tests/)
  sources.py         Regras das fontes do api.json: built-ins, cadeado de credencial, sonda, edição (puro)
  download_progress.py  Códigos de erro, peso por depot, barra monotônica (puro)
  fixes.py           Fixes: catálogo, aplicar/remover, estado do Proton, launch options, ProtonDB
  fix_catalog.py     Catálogos de fix lua.tools + Ryuu (parse puro + I/O)
  fix_log.py         Leitura do log de fix na pasta do jogo (puro)
  lua_tools_auth.py  Sessão do lua.tools por código de 6 caracteres
  proton.py          CompatToolMapping, LaunchOptions, WINEDLLOVERRIDES, launcher do crack (puro + leitura)
  runtime.py         Runtime do SLSsteam (enter-the-wired | slsteam-moon) e motor de download (ddm | steam)
  runtime_migration.py  Troca opt-in para slsteam-moon (setup.sh deles) e reversão
  manifest_pins.py   ManifestPins do slsteam-moon: fixar versão por depot, travar update
  slssteam_ops.py    config.yaml do SLSsteam: tokens, DLCs, FakeAppId, Headcrab
  api_manifest.py    api.json, credenciais Hubcap/Ryuu, busca de jogos
  http_client.py     Cliente HTTP async sobre urllib (substitui httpx)
  achievements.py    SLScheevo | goldberg.py | workshop.py | steamless.py
  installer.py       Instalador de dependências (enter-the-wired)
  steam_utils.py     Parser VDF, bibliotecas Steam, resolução de caminho de jogo
  config.py          Constantes (URLs de API, timeouts, nomes de arquivo)
  utils.py           read/write de texto e JSON
src/
  api.ts             Ponte frontend->backend (um wrapper tipado por método)
  i18n.ts            Traduções EN + PT-BR (hook useT)
  routes.ts          Constantes de rota
  pages/             GameList (principal), GameDetail, Downloads, Settings, Help
  components/        GameCard, ProgressBar, ActionButton, LibraryPickerModal, ...
```

Docs complementares: `README.md` (uso/instalação), `DESIGN.md` (decisões de arquitetura e fluxos de dados), `CONTRIBUTING.md` (setup de contribuição).

## Regras críticas

Estas são as que quebram o plugin silenciosamente se ignoradas:

1. **Todo método em `main.py` é `async` e retorna uma _string_ JSON.** Use sempre o helper `_j(...)` — o `parseResult()` do `src/api.ts` faz `JSON.parse` no retorno cru. Retornar um dict quebra o frontend.
2. **Adicionar uma funcionalidade nova exige 3 pontos de edição:** a função em `backend/<modulo>.py`, o wrapper `async` em `main.py`, e o wrapper tipado em `src/api.ts`. Esquecer um deles é o erro mais comum.
3. **O backend não pode ter dependências externas.** Nada de `httpx`, `requests`, `aiohttp`, `yaml`, `pyyaml`. Para HTTP use `backend/http_client.py`; para YAML/VDF/ACF use os parsers já existentes em `slssteam_config.py` / `steam_utils.py`.
4. **I/O bloqueante nunca roda no event loop.** Envolva em `await loop.run_in_executor(None, funcao_sync, ...)` — veja `fixes.py:119` e `downloads.py:845` como referência.
5. **O Decky roda como root, e o usuário nem sempre é `deck`.** Caminhos do usuário vêm de `user_path(".local/share/...")` / `user_home()` em `backend/paths.py` — nunca escreva `/home/deck`, nem use `~`, `os.path.expanduser()` ou `$HOME` (apontam para `/root`). Para rodar algo como o usuário use `user_name()`; para `chown` de arquivos criados para ele, `user_owner()`. No Bazzite e em outras distros a home é `/var/home/<user>` e o usuário tem outro nome.
6. **Nunca hardcode caminhos.** Use os helpers de `backend/paths.py` (`find_steam_root`, `get_depotcache_dir`, `get_slssteam_config_path`, `data_path`, ...), que cobrem as várias localizações possíveis do Steam/SLSsteam/ACCELA.
7. **Toda string visível ao usuário vai para `src/i18n.ts`**, nos dois blocos (`en` e `pt-BR`), e é lida via o hook `useT()`. Não deixe texto literal em componente.
8. **Em `main.py`, os imports do backend ficam dentro do corpo de cada método**, nunca no topo do arquivo (o topo só faz `sys.path.insert` de `backend/`). Siga esse padrão em métodos novos: assim um erro em um módulo isolado não impede o plugin de carregar.

## Padrões

- **Operações longas** (download, aplicar fix, gerar conquistas) seguem o padrão *start + poll*: um método `start_x` dispara a task e um `get_x_status` é consultado em polling pelo frontend. Estado fica em dicts de módulo (ex.: `DOWNLOAD_STATE`, `DOWNLOAD_TASKS`).
- **Retorno padronizado**: `{"success": bool, ...}` e, em falha, `{"success": false, "error": "..."}`.
- **Tratamento de erro é defensivo**: helpers de leitura retornam valor vazio em vez de levantar exceção; funções expostas capturam `Exception` e devolvem `error` no JSON. Um plugin que levanta exceção derruba a UI do Game Mode.
- **Logging** via `decky.logger`, com prefixo `DeckTools: ` na mensagem.
- **Página em tela cheia rola dentro de `ScrollPage`** (`src/components/ui.tsx`), nunca num `<div>` solto que cresce além da tela. Senão o Steam rola a raiz da UI inteira (barra de cima e legenda de botões saem do lugar), e o último item fica escondido atrás da legenda. `ScrollPage` começa 40px abaixo do topo, termina acima da legenda (`calc(100% - 84px)`) e usa `overflow: clip` por fora. Páginas com `Tabs`/`SidebarNavigation` usam o mesmo invólucro externo com `overflow: "clip"` (veja `GameDetail.tsx` e `Settings.tsx`).
- **Linha só de informação não recebe foco**: use `InfoRow` (`focusable={false}`). Um `Field` focável sem destaque visível perde o cursor e faz LB/RB arrastar a tela inteira.
- **Botão/cartão customizado define as próprias cores** (fundo, texto e destaque de foco via `onGamepadFocus`/`onGamepadBlur`). O fundo padrão do `DialogButton` é claro e deixa texto cinza ilegível.

## Git e release

- Branch principal: `master`. Commits em Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`).
- Release: subir a versão em `package.json` e criar uma tag `v*` — o workflow `.github/workflows/release.yml` builda e publica o `DeckTools.zip`.
- O zip publicado contém apenas: `plugin.json`, `main.py`, `package.json`, `LICENSE`, `dist/`, `backend/`.
- Licença: **AGPL-3.0-only** (até a v0.6.1 era MIT). Código adaptado do [luatools-moon](https://github.com/swwayps/luatools-moon) (AGPL-3.0) é permitido, desde que o arquivo traga o crédito no cabeçalho e o projeto entre na tabela de créditos do README.
- **Não versionados** (`.gitignore`): `deploy.sh`, `askpass.sh`, `.claude/`, `dist/`, `backend/appaccesstokens.json`. `deploy.sh` contém IP e senha do Deck local — nunca commite nem cole seu conteúdo em issues/PRs.

## Contexto do domínio

Termos que aparecem no código e não são óbvios:

- **SLSsteam** — emulador/hook do Steam que o plugin configura (`~/.config/SLSsteam/config.yaml`). É injetado via `LD_AUDIT` em `steam.sh`.
- **Headcrab** — script que repara/atualiza o SLSsteam quando o hash do `steamclient.so` deixa de ser reconhecido após update do Steam.
- **manifest / depot** — arquivos `.manifest` em `{steam_root}/depotcache/` mais um `.lua` em `config/stplug-in/{appid}.lua`, obtidos das APIs (Hubcap, ex-Morrenus; e Ryuu).
- **DDM** — DepotDownloaderMod, CLI .NET usada para baixar o conteúdo dos depots.
- **ACCELA** — instalador de dependências (Goldberg, DepotDownloader, .NET).
