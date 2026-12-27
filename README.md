# casanolagoita-posts

Imagens dos posts programados da @casanolagoita no Instagram. Cada pasta é apagada depois que o post vai ao ar.

O GitHub publica os posts sozinho, nos servidores dele. O seu Mac não precisa estar ligado.

## Como funciona

- Os posts, as datas e as legendas ficam no arquivo `posts.json`.
- Toda quinta-feira, das 19h às 20h45 (horário de Brasília), o GitHub roda o publicador a cada 15 minutos.
- Ele publica no máximo um post por vez: o mais antigo que já chegou na data e ainda não saiu.
- Antes de postar, ele confere os últimos 10 posts do Instagram. Se o post já está lá, ele só marca como publicado e não posta de novo.
- Depois de publicar, ele marca o post como `publicado` no `posts.json`, guarda o link e apaga a pasta das imagens.

| Post | Data |
| --- | --- |
| p5 Um brinde à pausa | 08/12/2026 (publicado) |
| p3 Por dentro da cabana | 17/12/2026 (publicado) |
| p1 Seu refúgio na natureza | 27/12/2026 (domingo), 17h — rodada extra pelo Mac |
| p2 Como é um dia na Casa no Lago? | 07/01/2027, 19h |
| p4 Aqui, o tempo anda mais devagar | 14/01/2027, 19h |

## 1. Colocar a chave do Composio (uma vez só)

1. **Abra o repositório no GitHub** e clique em **Settings** (no alto da página).
2. **No menu da esquerda**, clique em **Secrets and variables** e depois em **Actions**.
3. **Clique em New repository secret.**
4. **Em Name**, escreva exatamente `COMPOSIO_API_KEY`.
5. **Em Secret**, cole a sua chave de API do Composio. Clique em **Add secret**.

Deu certo quando `COMPOSIO_API_KEY` aparece na lista de segredos. O GitHub nunca mostra a chave de novo, nem nos registros.

## 2. Fazer um teste (não publica nada)

1. **Clique em Actions** (no alto da página do repositório).
2. **Na esquerda, clique em Publicar no Instagram.**
3. **Clique em Run workflow** (botão à direita).
4. **Deixe marcado "Só teste"**. Em "Post para testar" você pode escrever um id, por exemplo `p3`, ou deixar vazio para testar o próximo da fila.
5. **Clique no botão verde Run workflow.**

Deu certo quando a rodada fica com o sinal verde ✓. Clique nela, depois em **publicar** e no passo **Publicar**: aparecem os números dos containers e a frase "Nada foi publicado". O teste cria rascunhos no Instagram que ninguém vê e que somem sozinhos em até 24 horas.

Se ficar vermelho ✗, abra o passo **Publicar**: a linha que começa com `ERRO:` diz o que faltou.

Atenção: se você desmarcar "Só teste", ele publica de verdade, mas só um post que já chegou na data.

## 3. Ver o que foi publicado

- **No arquivo `posts.json`**: cada post publicado tem `"status": "publicado"`, o link em `permalink` e a hora em `publicado_em`.
- **Em Actions**: cada rodada fica registrada, com o link do post no passo **Publicar**.
- **No Instagram**: no perfil @casanolagoita.

## 4. Parar as publicações

1. **Clique em Actions** e, na esquerda, em **Publicar no Instagram**.
2. **Clique nos três pontinhos (…)** à direita e escolha **Disable workflow**.

Deu certo quando aparece o aviso "This workflow was disabled". Para voltar, faça o mesmo caminho e clique em **Enable workflow**.

## Para quem mexe no código

- `publicar.py`: o publicador (Python 3, sem bibliotecas extras). `python publicar.py --dry-run --post-id p3` faz o teste.
- `tests/`: testes sem internet. Rode `python -m unittest`.
- `.github/workflows/publicar.yml`: o agendamento. `testes.yml` roda os testes em cada pull request.
- O Instagram é chamado pela API REST do Composio (`POST https://backend.composio.dev/api/v3.1/tools/execute/{tool}`, cabeçalho `x-api-key`). Cada chamada leva o `user_id` dono da conexão, lido no começo da rodada em `GET https://backend.composio.dev/api/v3.1/connected_accounts/{id}`.
