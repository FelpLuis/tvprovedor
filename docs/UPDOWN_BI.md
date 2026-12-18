# UpDown BI — telas das TVs da operação

Três telas de indicadores para as TVs de 50", no visual da TV de alertas do NOC:

| Tela | Endereço | Planilha (aba "Lançamentos") |
|---|---|---|
| TV Analistas + CS | https://bi.updown.com.br/tv.html?tv=analistas | TV Analistas + CS - Lançamentos |
| TV Cobrança | https://bi.updown.com.br/tv.html?tv=cobranca | TV Cobrança - Lançamentos |
| TV Liderança | https://bi.updown.com.br/tv.html?tv=lideranca | TV Liderança - Lançamentos |

`https://bi.updown.com.br/` mostra a lista das três telas.

## Como funciona

- Os arquivos ficam em `frontend/bi/` e são servidos pelo próprio UpDown Digital em `/bi`
  (também abrem em `https://tv.updown.com.br/bi/...`).
- A operação preenche as planilhas no Google Sheets. A tela lê a aba **Lançamentos** a cada
  2 minutos e soma cada indicador **do mês atual** (coluna Data em dd/mm/aaaa).
- As planilhas precisam estar em **Compartilhar → Qualquer pessoa com o link → Leitor**. Sem isso a
  tela mostra "Sem atualização".
- Na planilha da **Liderança**, Vendas (da Cobrança), Cancelamentos e Revertidos (da Analistas + CS)
  são automáticos, via `IMPORTRANGE` na aba **Importado**. Na primeira vez, alguém com acesso precisa
  abrir essa aba, clicar em A4 e em H4 e escolher "Permitir acesso".
- Os IDs das planilhas estão em `frontend/bi/tv.js` (`TVS`). Não renomeie a aba nem os títulos
  das colunas: a tela encontra os dados por esses nomes.

## Publicar em bi.updown.com.br (uma vez)

1. **DNS** (HostGator → cPanel → Zone Editor de `updown.com.br`): registro `A` `bi` → `190.111.110.13`.
   Confira com `dig +short bi.updown.com.br`.
2. **Código**: `sudo /opt/updown-digital/app/scripts/update.sh` (traz `frontend/bi` e reinicia o serviço).
3. **Caddy** (mesmo cuidado do passo do `tv.updown.com.br` em `INSTALACAO.md`):

```bash
sudo cp -a /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-$(date +%Y%m%d-%H%M%S)
```

```bash
sudo tee -a /etc/caddy/Caddyfile < /opt/updown-digital/app/deploy/Caddyfile.bi.updown.com.br
```

```bash
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy
```

O Caddy emite o certificado HTTPS sozinho assim que o DNS responder. Se a validação falhar,
restaure o backup e recarregue.

4. **Teste**: `curl -sI https://bi.updown.com.br/tv.html | head -1` deve responder `200`.

## Nas TVs

- **TV gerenciada pelo UpDown Digital**: cadastre um dashboard do tipo **UpDown BI** com a URL interna
  `/bi/tv.html?tv=lideranca` (ou `analistas`, `cobranca`) e associe à TV de perfil `UPDOWN_BI_PLAYER`.
- **Outra TV/navegador**: abra o endereço da tabela em tela cheia.

As atualizações seguintes das telas chegam com o `scripts/update.sh`, sem mexer no Caddy.
