import os  # Acessa variáveis de ambiente do sistema operacional
import json  # Converte entre strings JSON e estruturas Python
import logging  # Controla o nível de mensagens de log da aplicação
from datetime import datetime  # Disponível para manipulação de datas/horários
from fastapi import FastAPI, HTTPException, Depends  # Framework web, exceções HTTP e injeção de dependência
from fastapi.middleware.cors import CORSMiddleware  # Middleware para habilitar CORS
from pydantic import BaseModel, Field  # Validação e tipagem de schemas de entrada/saída
from groq import AsyncGroq  # Cliente assíncrono oficial da API da Groq
from sqlalchemy.orm import Session  # Sessão de transações do ORM SQLAlchemy
from dotenv import load_dotenv  # Carrega variáveis definidas em um arquivo .env

from database import SessionLocal, engine, Base, Simulado, Questao, HistoricoDesempenho  # Modelos e conexão do banco

# ==========================================
# 1. CONFIGURAÇÕES INICIAIS E CHAVE API
# ==========================================
load_dotenv()  # Carrega variáveis do .env para os.environ

CHAVE_BACKUP = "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"  # Fallback local caso a variável de ambiente não exista
GROQ_API_KEY = os.getenv("GROQ_API_KEY", CHAVE_BACKUP)  # Lê o nome da variável GROQ_API_KEY ou usa o backup

Base.metadata.create_all(bind=engine)  # Cria as tabelas no banco caso ainda não existam

def get_db():  # Fornece uma sessão de banco por requisição
    db = SessionLocal()  # Abre nova sessão
    try: yield db  # Entrega a sessão para a rota via Depends
    finally: db.close()  # Fecha a sessão ao concluir a requisição

app = FastAPI(title="E.T.E.M.A.R Blue Adaptive")  # Instancia a aplicação FastAPI
logging.getLogger('uvicorn.access').setLevel(logging.WARNING)  # Silencia logs HTTP comuns (200), mantendo avisos/erros

app.add_middleware(  # Registra o middleware de CORS na aplicação
    CORSMiddleware,  # Classe de CORS do Starlette/FastAPI
    allow_origins=["*"],  # Permite requisições de qualquer origem
    allow_credentials=True,  # Permite envio de cookies/credenciais
    allow_methods=["*"],  # Permite todos os métodos HTTP (GET, POST, etc.)
    allow_headers=["*"],  # Permite todos os cabeçalhos HTTP
)

client = AsyncGroq(api_key=GROQ_API_KEY)  # Instancia o cliente assíncrono da Groq

# ==========================================
# 2. MOLDES PYDANTIC
# ==========================================
class RequisicaoSimulado(BaseModel):  # Schema de entrada para geração de simulados
    texto: str = Field(..., description="Texto base extraído do PDF")  # Texto fonte obrigatório
    reforco: bool = Field(False, description="Se for True, foca nos erros passados")  # Ativa modo adaptativo de reforço
    quantidade: int = Field(5, ge=1, le=20, description="Quantidade de questões")  # Quantidade entre 1 e 20 (padrão 5)

class RegistroResultado(BaseModel):  # Schema de entrada para registrar acertos e erros
    temas_certos: list[str]  # Lista de temas acertados pelo aluno
    temas_errados: list[str]  # Lista de temas errados pelo aluno

# ==========================================
# 3. ROTAS DA API
# ==========================================
@app.post("/api/resultado")  # Rota POST para salvar o desempenho do aluno
def salvar_resultado(resultado: RegistroResultado, db: Session = Depends(get_db)):  # Recebe resultado e sessão do banco
    for tema in resultado.temas_certos:  # Itera sobre os temas acertados
        db.add(HistoricoDesempenho(tema=tema, acertou=True))  # Adiciona registro de acerto na sessão
    for tema in resultado.temas_errados:  # Itera sobre os temas errados
        db.add(HistoricoDesempenho(tema=tema, acertou=False))  # Adiciona registro de erro na sessão
    db.commit()  # Confirma e persiste os registros no banco
    return {"status": "sucesso"}  # Retorna confirmação da operação

@app.post("/api/simulado")  # Rota POST assíncrona para gerar um novo simulado
async def gerar_simulado(req: RequisicaoSimulado, db: Session = Depends(get_db)):  # Recebe requisição e sessão do banco
    if len(req.texto) < 50:  # Verifica se o texto fonte é curto demais
        raise HTTPException(status_code=400, detail="Texto muito curto.")  # Retorna erro 400 se tiver menos de 50 caracteres

    instrucao_adaptativa = ""  # Texto extra injetado no prompt quando reforco=True
    if req.reforco:  # Verifica se o modo adaptativo está ativo
        erros_recentes = db.query(HistoricoDesempenho.tema).filter(HistoricoDesempenho.acertou == False).order_by(HistoricoDesempenho.id.desc()).limit(10).all()  # Busca últimos 10 erros
        temas_fracos = list(set([e[0] for e in erros_recentes]))  # Extrai nomes únicos dos temas com erro
        if temas_fracos:  # Só adiciona instrução se houver temas errados registrados
            instrucao_adaptativa = f"""
            ATENÇÃO! O aluno tem errado os seguintes temas recentemente: {', '.join(temas_fracos)}.
            Crie questões difíceis focadas nestes temas específicos usando o contexto do texto.
            """  # Instrução de foco nos pontos fracos do aluno

    # Define as diretrizes pedagógicas, de dificuldade e o formato JSON esperado da IA
    prompt_sistema = f"""Você é uma IA de Alta Performance Especialista em Bancas de Concurso e ENEM.
    Sua missão é criar UM SIMULADO DE ALTO NÍVEL com EXATAMENTE {req.quantidade} questões baseadas no texto fornecido.
    
    REGRA DE QUANTIDADE ABSOLUTA:
    Você DEVE gerar EXATAMENTE {req.quantidade} itens na lista "questoes". Nem uma a mais, nem uma a menos. Se o usuário pediu {req.quantidade}, você criará {req.quantidade}.
    
    REGRAS DE QUALIDADE (ANTI-QUESTÕES BOBAS):
1. PROIBIDO perguntas óbvias (ex: "Qual é a cor do cavalo branco?").
2. Exija interpretação de texto profunda, inferência, pensamento crítico e lógica avançada.
3. ESTRUTURA ENEM: Toda pergunta deve ter uma "Situação-Problema" conectada ao texto.
4. DISTRATORES: As alternativas erradas não podem ser absurdas. Elas devem ser as famosas "pegadinhas", parecendo corretas para o aluno desatento.
    {instrucao_adaptativa}
    
    FORMATO JSON DE SAÍDA EXIGIDO:
    {{
        "titulo": "Simulado Alta Performance: [Tema do Texto]",
        "questoes":[
            {{
                "dificuldade": "Difícil",
                "tema_especifico": "Conceito Exato Testado (Ex: Interpretação, Cálculo X, Teoria Y)",
                "pergunta": "Contexto e Situação-Problema baseada no texto. \\n\\nComando direto da questão:",
                "opcoes":[
                    "A) Alternativa",
                    "B) Alternativa",
                    "C) Alternativa",
                    "D) Alternativa",
                    "E) Alternativa"
                ],
                "correta": 0, // DEVE SER UM NÚMERO DE 0 A 4 (0=A, 1=B, 2=C, 3=D, 4=E)
                "explicacao": "Explique com riqueza de detalhes por que a resposta é certa e destrua as alternativas incorretas mostrando o erro lógico delas.",
                "dica_tutor": "Dica prática ou macete para o aluno acertar isso na próxima vez."
            }}
            // ATENÇÃO: REPITA ESTE BLOCO ACIMA EXATAMENTE {req.quantidade} VEZES.
        ]
    }}
    
    NÃO ESCREVA MAIS NADA ALÉM DO JSON.
    """

    try:  # Captura falhas na chamada à API, parsing ou persistência
        chat_completion = await client.chat.completions.create(  # Envia o prompt de forma assíncrona para a Groq
            messages=[  # Lista de mensagens do chat
                {"role": "system", "content": prompt_sistema},  # Instrução de sistema
                {"role": "user", "content": f"Material Fonte:\n{req.texto}"}  # Conteúdo base enviado pelo usuário
            ],
            model="llama-3.3-70b-versatile",  # Modelo LLM utilizado
            max_tokens=8000,  # Limite máximo de tokens na resposta
            temperature=0.4,  # Grau de criatividade/variação das respostas
            response_format={"type": "json_object"}  # Solicita resposta estritamente em formato JSON
        )
        
        conteudo_resposta = chat_completion.choices[0].message.content  # Extrai o texto JSON retornado pelo modelo
        
        try:  # Tenta converter a resposta de texto em dicionário Python
            resultado = json.loads(conteudo_resposta)  # Faz o parse do JSON
        except json.JSONDecodeError:  # Caso o JSON venha malformado
            raise HTTPException(status_code=500, detail="A IA falhou em compilar o JSON perfeitamente. Tente novamente.")  # Dispara erro de falha no parse

        if "questoes" in resultado:  # Garante que a chave "questoes" existe no retorno
            resultado["questoes"] = resultado["questoes"][:req.quantidade]  # Limita ao número exato pedido

        novo_simulado = Simulado(titulo=resultado.get("titulo", "Simulado IA"), is_reforco=req.reforco)  # Cria instância do simulado
        db.add(novo_simulado)  # Adiciona simulado à sessão do banco
        db.commit()  # Salva o simulado para gerar o ID primário
        db.refresh(novo_simulado)  # Atualiza o objeto com o ID gerado pelo banco

        for q in resultado.get("questoes",[]):  # Itera sobre cada questão gerada
            nova_questao = Questao(  # Cria registro da questão vinculado ao simulado
                simulado_id=novo_simulado.id,  # Chave estrangeira do simulado
                pergunta=q.get("pergunta", "Erro no enunciado"),  # Enunciado da questão
                opcoes=json.dumps(q.get("opcoes",["A) Erro", "B)", "C)", "D)", "E)"])),  # Serializa lista de opções como JSON
                correta=int(q.get("correta", 0)),  # Índice da alternativa correta (0 a 4)
                explicacao=q.get("explicacao", "Sem explicação"),  # Comentário detalhado da resposta
                dica_tutor=q.get("dica_tutor", ""),  # Dica de estudo para o tema
                tema_especifico=q.get("tema_especifico", "Geral")  # Tema avaliado na questão
            )
            db.add(nova_questao)  # Adiciona a questão à sessão do banco
        db.commit()  # Salva todas as questões de uma vez

        return resultado  # Retorna o simulado gerado para o cliente

    except Exception as e:  # Captura qualquer erro não tratado no bloco acima
        print(f"🚨 ERRO API E.T.E.M.A.R: {e}")  # Exibe o erro no log do servidor
        raise HTTPException(status_code=500, detail=str(e))  # Retorna erro HTTP 500 ao cliente

if __name__ == "__main__":  # Executa apenas quando o script é rodado diretamente
    import uvicorn  # Importa o servidor ASGI Uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=3000, reload=True)  # Sobe a API na porta 3000 com auto-reload
