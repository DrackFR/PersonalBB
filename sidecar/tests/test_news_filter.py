"""Topic filter cases with real October 2026 headlines — the same cases as Soar-Terminal's
supabase/tests/news_filter.test.ts, so both implementations stay in lockstep."""

import _isolation  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import unittest

from personalbb_worker.news_filter import off_topic

# (url, RSS category, title, expected reason; None = stays in the feed)
CASES = [
    # Section in the URL or the category
    ("https://exame.com/esporte/harry-kane-e-alexia-putellas-ganham-bola-de-ouro-2026-veja-todos-os-premiados/", "Esporte",
     "Harry Kane e Alexia Putellas ganham Bola de Ouro 2026; veja todos os premiados", "esporte"),
    ("https://exame.com/ciencia/quarto-frio-ou-quente-como-a-temperatura-pode-afetar-a-qualidade-do-sono/", "Ciência",
     "Quarto frio ou quente? Como a temperatura pode afetar a qualidade do sono", "ciência e saúde"),
    ("https://exame.com/pop/maxxing-e-a-palavra-do-ano-de-2026-entenda-o-significado/", "Pop", "‘Maxxing’ é a palavra do ano de 2026; entenda o significado", "entretenimento"),
    ("https://exame.com/carreira/com-quase-30-anos-de-carreira-ela-voltou-a-estudar/", "Carreira",
     "Com quase 30 anos de carreira, ela voltou a estudar para ter voz no conselho: ‘Precisei me adaptar’", "carreira"),
    ("https://www.infomoney.com.br/esportes/flamengo-atletico-mg-onde-assistir-3/", "Esportes", "Flamengo x Atlético-MG: Onde assistir?", "esporte"),
    ("https://www.seudinheiro.com/2026/lifestyle/sapatilha-da-new-balance-tenis-de-bale/", "Lifestyle",
     "Sapatilha da New Balance? Tênis de balé são a tendência da vez entre marcas esportivas", "estilo de vida"),
    ("https://valor.globo.com/patrocinado/pressworks/noticia/2026/10/26/catho-anuncia-mais-de-200-vagas-para-dentista-1.ghtml", "valor",
     "Catho anuncia mais de 200 vagas para dentista; Confira a média salarial", "patrocinado"),
    ("https://valor.globo.com/patrocinado/dino/noticia/2026/10/26/cirurgias-de-catarata-1.ghtml", "valor", "Cirurgias de catarata e facorrefrativa melhoram a visão", "patrocinado"),
    ("https://g1.globo.com/economia/especial-publicitario/lemfi/noticia/2026/10/22/lemfi-amplia.ghtml", "G1",
     "LemFi amplia serviços financeiros para brasileiros que vivem no exterior", "patrocinado"),
    ("https://redir.folha.com.br/redir/online/mercado/rss091/*https://www1.folha.uol.com.br/esporte/2026/10/sao-paulo-empata-com-mirassol.shtml", None,
     "São Paulo empata com Mirassol e mantém jejum como visitante", "esporte"),
    ("https://redir.folha.com.br/redir/online/mercado/rss091/*https://www1.folha.uol.com.br/equilibrio/2026/10/home-office-revela-vida-pessoal.shtml", None,
     "Home office revela vida pessoal e melhora colaboração no trabalho", "ciência e saúde"),
    ("https://g1.globo.com/loterias/mega-sena/noticia/2026/10/25/mega-sena-acumulada.ghtml", "G1",
     "Mega-Sena acumulada: prêmio estimado de R$ 300 milhões pode ser o 2º maior da história dos sorteios regulares", "loteria"),
    ("https://g1.globo.com/turismo-e-viagem/noticia/2026/10/22/hospede-de-airbnb.ghtml", "G1", "Hóspede de Airbnb não será mais obrigado a lavar louça e tirar lixo no check-out", "estilo de vida"),
    ("https://g1.globo.com/trabalho-e-carreira/noticia/2026/10/23/dia-do-servidor-publico-veja.ghtml", "G1", "Dia do Servidor Público é feriado nacional ou ponto facultativo? Veja quem folga", "carreira"),
    ("https://g1.globo.com/economia/agronegocios/globo-rural/noticia/2026/10/23/conheca-duas-variedades.ghtml", "G1", "Conheça duas variedades de mirtilo indicadas para o Cerrado", "variedades"),
    ("https://ge.globo.com/futebol/times/flamengo/noticia/2026/10/26/flamengo-vence.ghtml", None, "Flamengo vence e assume a liderança", "esporte"),
    ("https://www.moneytimes.com.br/corinthians-e-palmeiras-decidem-titulo/", "Esportes", "Corinthians e Palmeiras decidem título no domingo", "esporte"),
    # No section: unambiguous title terms
    ("https://www.moneytimes.com.br/bola-de-ouro-2026-veja-os-vencedores/", "Internacional", "Bola de Ouro 2026: veja os vencedores", "esporte"),
    ("https://braziljournal.com/mega-da-virada-deve-pagar-r-1-bi/", "Negócios", "Mega da Virada deve pagar R$ 1 bi", "loteria"),
    # Stay: markets, companies, politics, world, technology
    ("https://www.infomoney.com.br/politica/partido-de-flavio-bolsonaro-reconhece-vitoria-eleitoral-de-lula/", "Política",
     "Partido de Flávio Bolsonaro reconhece vitória eleitoral de Lula", None),
    ("https://valor.globo.com/politica/eleicoes-2026/noticia/2026/10/26/flavio-bolsonaro-reve-estrategia.ghtml", "valor",
     "Flávio Bolsonaro revê estratégia por ser baixa chance de eleição ser anulada, dizem especialistas", None),
    ("https://valor.globo.com/financas/noticia/2026/10/26/ouro-sobe-e-supera-us-4-mil-por-onca.ghtml", "valor", "Ouro sobe e supera US$ 4 mil por onça à espera de decisão do Fed", None),
    ("https://exame.com/tecnologia/vivo-e-starlink-lancam-conexao-direta/", "Tecnologia", "Como vai funcionar a parceria entre Vivo e Starnlink para internet por satélite no celular?", None),
    ("https://exame.com/mundo/trump-promete-us-1-milhao/", "Mundo", "Trump promete US$ 1 milhão por denúncias de fraude eleitoral nos EUA", None),
    ("https://www.infomoney.com.br/mercados/gerdau-ggbr4-resultados-terceiro-trimestre-2026/", "Mercados", "Gerdau (GGBR4) tem lucro de R$ 1,52 bilhão no 3º tri, alta anual de 39,7%", None),
    ("https://braziljournal.com/bloody-monday-b3-e-csn-desabam-40-btg-e-bb-mergulham-30/", "Negócios", "‘Bloody Monday’: B3 e CSN desabam 40%, BTG e BB mergulham 30%", None),
    ("https://c-level.folha.uol.com.br/negocios/2026/10/fim-da-6x1-faz-turismo-redesenhar-operacoes.shtml", None,
     "Fim da 6x1 faz turismo redesenhar operações às vésperas da temporada de verão", None),
    ("https://www.seudinheiro.com/2026/bolsa-dolar/ibovespa-em-choque/", "Bolsa e dólar", "Ibovespa em choque: várias ações derretem mais de 40% após virada de Lula", None),
    ("https://agenciadenoticias.ibge.gov.br/agencia-noticias/2012-agencia-de-noticias/noticias/45000-ipca-15.html", "Release", "IPCA-15 fica em 0,32% em outubro", None),
    # A double meaning in economic news does not drop the item
    ("https://www.moneytimes.com.br/a-escalacao-da-equipe-economica/", "Política", "A escalação da equipe econômica de Lula 4", None),
    ("https://braziljournal.com/ipo-nao-e-loteria/", "Negócios", "IPO não é loteria: o que os gestores olham antes de entrar", None),
    # A ticker code in the title rescues the item, except sponsored content
    ("https://exame.com/saude/hapvida-hapv3-dispara-apos-reajuste/", "Saúde", "Hapvida (HAPV3) dispara após reajuste de planos", None),
    ("https://valor.globo.com/patrocinado/dino/noticia/2026/10/26/gerdau-ggbr4-patrocina.ghtml", "valor", "Gerdau (GGBR4) patrocina feira de inovação", "patrocinado"),
]


class OffTopicTest(unittest.TestCase):
    def test_cases(self):
        for url, category, title, expected in CASES:
            with self.subTest(title=title):
                self.assertEqual(off_topic(url, category, title), expected)


if __name__ == "__main__":
    unittest.main()
