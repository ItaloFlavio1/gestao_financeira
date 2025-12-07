from flask import Flask, render_template, redirect, url_for, request, flash
from flask_login import LoginManager, login_user, login_required, logout_user, current_user
from sqlalchemy import func, extract
from datetime import datetime, date, timedelta
from dateutil.relativedelta import relativedelta
import uuid

# Importando do nosso arquivo models.py
from models import db, User, Category, Account, Transaction

app = Flask(__name__)
app.config['SECRET_KEY'] = 'chave_secreta_super_segura'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///finance.db'

db.init_app(app)

login_manager = LoginManager()
login_manager.login_view = 'login' 
login_manager.init_app(app)

# --- FUNÇÕES DE ADMINISTRAÇÃO E AUTENTICAÇÃO ---

# Função para verificar se o usuário é Administrador (ID 1)
def is_admin():
    # Usamos id==1 ou username=='admin' como fallback durante o desenvolvimento
    return current_user.is_authenticated and (current_user.id == 1 or current_user.username == 'admin')

# Decorador para restringir acesso ao Admin
def admin_required(f):
    def wrapper(*args, **kwargs):
        if not is_admin():
            flash('Acesso negado! Somente o administrador pode acessar esta página.', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    wrapper.__name__ = f.__name__
    return wrapper

@login_manager.user_loader
def load_user(user_id):
    user = db.session.get(User, int(user_id))
    
    if user:
        # Verifica a data de expiração do acesso, exceto para o admin
        if user.access_end_date and user.access_end_date < date.today() and user.username != 'admin':
            logout_user()
            flash('Seu acesso expirou. Contate o administrador.', 'danger')
            return None
            
    return user

# --- FUNÇÃO AUXILIAR DE DATAS DO CARTÃO (CORRIGIDA) ---
def calcular_vencimento_fatura(data_compra, dia_fechamento, dia_vencimento):
    """
    Calcula em qual fatura (mês/ano) uma compra vai cair, baseando-se no dia de fechamento.
    """
    
    # 1. Determinar o mês de referência da fatura (o mês que a fatura "pertence")
    if data_compra.day >= dia_fechamento:
        # Se a compra for feita NO dia do fechamento ou DEPOIS, ela cai na próxima fatura.
        mes_fatura = data_compra + relativedelta(months=1)
    else:
        # Se a compra for feita ANTES do dia do fechamento, ela cai na fatura atual.
        mes_fatura = data_compra

    # 2. Calcular a data de vencimento (due_date)
    # A data de vencimento deve ser no 'mes_fatura', no 'dia_vencimento' definido.
    try:
        data_vencimento = mes_fatura.replace(day=dia_vencimento)
    except ValueError:
        # Resolve problemas como o dia 31 cair em fevereiro, ajustando para o último dia do mês
        data_vencimento = mes_fatura + relativedelta(day=dia_vencimento)
        
    return data_vencimento.date() # Retorna apenas a data, sem a hora

# --- ROTAS DE AUTENTICAÇÃO ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        
        if user and user.password == password:
            # Verifica expiração antes de logar (Lógica duplicada para robustez)
            if user.access_end_date and user.access_end_date < date.today() and user.username != 'admin':
                flash('Seu acesso expirou. Contate o administrador.', 'danger')
                return redirect(url_for('login'))
                
            login_user(user)
            return redirect(url_for('index'))
        else:
            flash('Login inválido! Verifique usuário e senha.')
            
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        if User.query.filter_by(username=username).first():
            flash('Usuário já existe! Tente outro.')
        else:
            # Novo usuário tem acesso limitado a 1 semana por padrão (para teste)
            access_end_date = date.today() + timedelta(weeks=1)
            
            new_user = User(username=username, password=password, access_end_date=access_end_date)
            db.session.add(new_user)
            # COMMIT 1: Salva o usuário para gerar o new_user.id
            db.session.commit()
            
            # Cria categorias padrão (AGORA new_user.id EXISTE)
            padrao = [
                Category(name='Salário', type='income', user_id=new_user.id),
                Category(name='Pagamento Fatura', type='expense', user_id=new_user.id),
                Category(name='Alimentação', type='expense', user_id=new_user.id),
                Category(name='Lazer', type='expense', user_id=new_user.id)
            ]
            db.session.add_all(padrao)
            # COMMIT 2: Salva as categorias usando o new_user.id
            db.session.commit()

            login_user(new_user)
            flash(f'Conta criada! Seu acesso expira em {access_end_date.strftime("%d/%m/%Y")}.', 'info')
            return redirect(url_for('index'))
            
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

# --- LÓGICA DE DADOS (DASHBOARD) ---
def get_financial_data(user_id, month, year):
    # 1. Contas Pagas ou Receitas (Fluxo Realizado)
    transactions = Transaction.query.filter(
        Transaction.user_id == user_id,
        # Excluímos 'transfer' dos relatórios de receita/despesa
        Transaction.type != 'transfer', 
        extract('month', Transaction.due_date) == month,
        extract('year', Transaction.due_date) == year
    ).order_by(Transaction.date.desc()).all()
    
    # Filtra transações que não são transferências
    non_transfer_transactions = [t for t in transactions if t.type != 'transfer']
    
    realized_trans = [t for t in non_transfer_transactions if t.paid]
    bills_to_pay = [t for t in non_transfer_transactions if not t.paid]

    income_month = sum(t.amount for t in realized_trans if t.type == 'income')
    expense_month = sum(t.amount for t in realized_trans if t.type == 'expense')
    
    # Saldo Atual (Banco + Carteira) - Cálculo de SALDO TOTAL
    acc_types = db.session.query(Account.id).filter(Account.user_id==user_id, Account.type!='credit_card').all()
    valid_acc_ids = [acc.id for acc in acc_types]
    
    total_in = db.session.query(func.sum(Transaction.amount)).filter(
        Transaction.user_id==user_id, Transaction.type=='income', Transaction.paid==True, Transaction.account_id.in_(valid_acc_ids)
    ).scalar() or 0
    
    total_out = db.session.query(func.sum(Transaction.amount)).filter(
        Transaction.user_id==user_id, Transaction.type=='expense', Transaction.paid==True, Transaction.account_id.in_(valid_acc_ids)
    ).scalar() or 0
    
    initial = db.session.query(func.sum(Account.initial_balance)).filter(Account.user_id==user_id, Account.type!='credit_card').scalar() or 0
    
    current_balance = (initial + total_in) - total_out

    # Gráficos
    category_map = {}
    for t in realized_trans:
        if t.type == 'expense':
            category_map[t.category.name] = category_map.get(t.category.name, 0) + t.amount
            
    cat_labels = list(category_map.keys())
    cat_values = list(category_map.values())

    def format_brl(value):
        return f"R$ {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    return {
        'income': format_brl(income_month),
        'expense': format_brl(expense_month),
        'balance': format_brl(current_balance),
        'transactions': realized_trans,
        'bills_to_pay': bills_to_pay,
        'cat_labels': cat_labels,
        'cat_values': cat_values
    }

@app.route('/')
@login_required
def index():
    now = datetime.now()
    try:
        selected_month = int(request.args.get('month', now.month))
        selected_year = int(request.args.get('year', now.year))
    except:
        selected_month = now.month
        selected_year = now.year

    data = get_financial_data(current_user.id, selected_month, selected_year)
    
    # ----------------------------------------------------
    # NOVO CÁLCULO DE SALDO INDIVIDUAL (Para os modais e selects)
    # ----------------------------------------------------
    
    # 1. Busca todas as contas do usuário
    all_accounts_db = Account.query.filter_by(user_id=current_user.id).all()
    
    updated_accounts = []
    
    for account in all_accounts_db:
        # Soma entradas e saídas de TODAS AS DATAS
        # Usamos filter(Transaction.type.in_(['income', 'transfer']))
        total_income = db.session.query(func.sum(Transaction.amount)).filter(
            Transaction.user_id == current_user.id, 
            Transaction.account_id == account.id,
            Transaction.paid == True,
            Transaction.type.in_(['income', 'transfer'])
        ).scalar() or 0
        
        # Filtra Saídas (expense e transfer)
        # Usamos filter(Transaction.type.in_(['expense', 'transfer']))
        total_expense = db.session.query(func.sum(Transaction.amount)).filter(
            Transaction.user_id == current_user.id, 
            Transaction.account_id == account.id,
            Transaction.paid == True,
            Transaction.type.in_(['expense', 'transfer'])
        ).scalar() or 0
        
        # Se for uma conta de débito/carteira, o saldo final é:
        if account.type != 'credit_card':
            current_account_balance = (account.initial_balance + total_income) - total_expense
        else:
            # Manter a lógica de cartão (Limite Consumido)
            # Para cartão, income são pagamentos, expense são gastos.
            # Saldo Consumido = Gastos (expense) - Pagamentos (income)
            total_card_expense = db.session.query(func.sum(Transaction.amount)).filter(
                Transaction.user_id == current_user.id, 
                Transaction.account_id == account.id,
                Transaction.paid == True,
                Transaction.type == 'expense' 
            ).scalar() or 0
            
            total_card_income = db.session.query(func.sum(Transaction.amount)).filter(
                Transaction.user_id == current_user.id, 
                Transaction.account_id == account.id,
                Transaction.paid == True,
                Transaction.type == 'income' 
            ).scalar() or 0
            
            current_account_balance = total_card_expense - total_card_income 

        # Anexar o saldo atualizado ao objeto (usando atributos dinâmicos para passar ao template)
        account.current_balance = current_account_balance
        
        updated_accounts.append(account)
    
    # Fim do Cálculo de Saldo Individual
    # ----------------------------------------------------


    # Lógica Cartão (Resumo)
    credit_cards = []
    cards_db = [acc for acc in updated_accounts if acc.type == 'credit_card']
    accounts_saldo = [acc for acc in updated_accounts if acc.type != 'credit_card']
    
    for card in cards_db:
        # 'card.current_balance' agora armazena o Limite Consumido
        current_invoice_used = card.current_balance
        available_limit = card.limit - current_invoice_used
        usage_percent = (current_invoice_used / card.limit * 100) if card.limit > 0 else 0
        
        credit_cards.append({
            'name': card.name, 'limit': card.limit, 'used': current_invoice_used,
            'available': available_limit, 'percent': usage_percent, 'id': card.id,
            'closing_day': card.closing_day, 'due_day': card.due_day
        })

    month_names = {1:'Janeiro', 2:'Fevereiro', 3:'Março', 4:'Abril', 5:'Maio', 6:'Junho', 7:'Julho', 8:'Agosto', 9:'Setembro', 10:'Outubro', 11:'Novembro', 12:'Dezembro'}

    return render_template('dashboard.html', 
                           **data,
                           credit_cards=credit_cards,
                           accounts=updated_accounts, # Passando a lista de contas atualizada
                           accounts_saldo=accounts_saldo, # Contas que servem para pagar (PicPay, Carteira, etc.)
                           selected_month=selected_month, selected_year=selected_year, month_names=month_names,
                           user=current_user)

@app.route('/graficos')
@login_required
def graficos():
    now = datetime.now()
    try:
        selected_month = int(request.args.get('month', now.month))
        selected_year = int(request.args.get('year', now.year))
    except:
        selected_month = now.month
        selected_year = now.year

    data = get_financial_data(current_user.id, selected_month, selected_year)
    month_names = {1:'Janeiro', 2:'Fevereiro', 3:'Março', 4:'Abril', 5:'Maio', 6:'Junho', 7:'Julho', 8:'Agosto', 9:'Setembro', 10:'Outubro', 11:'Novembro', 12:'Dezembro'}

    return render_template('graficos.html', 
                           **data,
                           accounts=current_user.accounts,
                           selected_month=selected_month, selected_year=selected_year, month_names=month_names,
                           user=current_user)

# --- CORREÇÃO DA ROTA NOVO LANÇAMENTO ---
@app.route('/novo', methods=['GET', 'POST'])
@login_required
def novo_lancamento():
    if request.method == 'GET':
        return render_template('lancamentos.html', accounts=current_user.accounts, categories=current_user.categories)

    if request.method == 'POST':
        try:
            desc = request.form.get('description')
            amount = float(request.form.get('amount'))
            type_trans = request.form.get('type')
            category_id = int(request.form.get('category_id'))
            
            # Dados básicos
            is_paid_form = 'is_paid' in request.form
            date_str = request.form.get('date') if is_paid_form else datetime.now().strftime('%Y-%m-%d')
            # CORREÇÃO: A conversão para date é suficiente.
            date_obj = datetime.strptime(date_str, '%Y-%m-%d').date() 
            
            due_date_str = request.form.get('due_date')
            # CORREÇÃO: A conversão para date é suficiente.
            due_date_obj = datetime.strptime(due_date_str, '%Y-%m-%d').date() if due_date_str else None
            
            # Conta
            account_id_val = request.form.get('account_id')
            account_id = int(account_id_val) if (is_paid_form and account_id_val) else None
            account = db.session.get(Account, account_id) if account_id else None

            # Parcelamento
            is_installment = 'is_installment' in request.form
            total_installments = int(request.form.get('total_installments')) if is_installment else 1
            installment_amount = amount / total_installments if is_installment else amount
            group_id = str(uuid.uuid4()) if is_installment else None

            # LOOP DAS PARCELAS
            for i in range(total_installments):
                # current_date_base JÁ É um objeto date/datetime, não precisa do .date()
                # O resultado da soma de date + relativedelta JÁ É um date object
                current_date_base = date_obj + relativedelta(months=i)
                
                final_date = current_date_base 
                final_due_date = None          
                final_paid = is_paid_form

                # 2. Lógica Específica: CARTÃO DE CRÉDITO
                if account and account.type == 'credit_card':
                    final_paid = True 
                    
                    # calcula_vencimento_fatura retorna um datetime.date object
                    final_due_date = calcular_vencimento_fatura(
                        current_date_base, 
                        account.closing_day, 
                        account.due_day
                    )
                    
                    # final_date já é um date object
                    final_date = current_date_base
                
                # 3. Lógica Específica: CONTA NORMAL / BOLETO
                else:
                    if is_paid_form:
                        # Se pagou à vista (débito/dinheiro), a data de vencimento = data da compra
                        final_due_date = current_date_base
                    else:
                        # Se é boleto pendente
                        if due_date_obj:
                            # Calcula o vencimento futuro
                            final_due_date = due_date_obj + relativedelta(months=i)
                        else:
                            # Se não informou vencimento (pendente), usa a data base
                            final_due_date = current_date_base

                new_trans = Transaction(
                    description=f"{desc} ({i+1}/{total_installments})" if is_installment else desc,
                    amount=installment_amount,
                    date=final_date,
                    due_date=final_due_date,
                    paid=final_paid,
                    type=type_trans,
                    user_id=current_user.id,
                    account_id=account_id,
                    category_id=category_id,
                    is_installment=is_installment,
                    installment_number=i+1,
                    total_installments=total_installments,
                    transaction_group_id=group_id
                )
                db.session.add(new_trans)
            
            db.session.commit()
            flash("Lançamento realizado com sucesso!", "success")
            return redirect(url_for('index'))
        except Exception as e:
            flash(f"Erro ao salvar: {e}", "danger")
            return redirect(url_for('novo_lancamento'))

# --- NOVA ROTA: PAGAR FATURA ---
@app.route('/pagar_fatura', methods=['POST'])
@login_required
def pagar_fatura():
    try:
        card_id = request.form.get('card_id')
        bank_id = request.form.get('account_id') 
        amount = float(request.form.get('payment_amount'))
        date_str = request.form.get('payment_date')
        date_obj = datetime.strptime(date_str, '%Y-%m-%d')

        # Buscar categoria de 'Pagamento Fatura'
        transfer_cat = Category.query.filter_by(name='Pagamento Fatura', user_id=current_user.id).first()
        category_id = transfer_cat.id if transfer_cat else None
        
        if not category_id:
             flash("Erro: Categoria 'Pagamento Fatura' não encontrada.", 'danger')
             return redirect(url_for('index'))


        # 1. Sai dinheiro da conta bancária (expense)
        saida = Transaction(
            description=f"Pgto Fatura Cartão", 
            amount=amount, date=date_obj, due_date=date_obj,
            paid=True, type='expense', user_id=current_user.id,
            account_id=bank_id, category_id=category_id
        )
        
        # 2. Entra 'crédito' no cartão (income)
        entrada = Transaction(
            description="Pagamento Recebido (Fatura)",
            amount=amount, date=date_obj, due_date=date_obj,
            paid=True, type='income', user_id=current_user.id,
            account_id=card_id, category_id=category_id 
        )
        
        db.session.add(saida); db.session.add(entrada)
        db.session.commit()
        flash("Fatura paga com sucesso!", "success")
    except Exception as e:
        flash(f"Erro ao pagar fatura: {e}", "danger")
        
    return redirect(url_for('index'))

# --- NOVA ROTA: TRANSFERÊNCIA ENTRE CONTAS ---
@app.route('/transferencia', methods=['POST'])
@login_required
def handle_transferencia():
    try:
        account_out_id = request.form.get('account_out_id')
        account_in_id = request.form.get('account_in_id')
        amount = float(request.form.get('amount'))
        date_str = request.form.get('date')
        # CORREÇÃO: A conversão para date é suficiente.
        date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
        
        if account_out_id == account_in_id:
            flash("Erro: Contas de origem e destino devem ser diferentes.", 'danger')
            return redirect(url_for('novo_lancamento'))
            
        # Buscar ou criar a categoria de Transferência
        transfer_cat = Category.query.filter_by(name='Transferência', user_id=current_user.id).first()
        if not transfer_cat:
            flash("Erro: Categoria 'Transferência' não encontrada. Execute /setup.", 'danger')
            return redirect(url_for('novo_lancamento'))
            
        category_id = transfer_cat.id

        # 1. SAÍDA (Transferência de tipo 'transfer')
        group_id = 'T'+str(uuid.uuid4())
        saida = Transaction(
            description=f"Transferência (Saída para {db.session.get(Account, account_in_id).name})",
            amount=amount, date=date_obj, due_date=date_obj,
            paid=True, type='transfer', user_id=current_user.id,
            account_id=account_out_id, category_id=category_id,
            transaction_group_id=group_id
        )
        
        # 2. ENTRADA (Transferência de tipo 'transfer')
        entrada = Transaction(
            description=f"Transferência (Entrada de {db.session.get(Account, account_out_id).name})",
            amount=amount, date=date_obj, due_date=date_obj,
            paid=True, type='transfer', user_id=current_user.id,
            account_id=account_in_id, category_id=category_id,
            transaction_group_id=group_id
        )
        
        db.session.add(saida); db.session.add(entrada)
        db.session.commit()
        flash(f"Transferência de R$ {amount:,.2f} realizada com sucesso!", "success")
        
    except Exception as e:
        flash(f"Erro ao processar transferência: {e}", "danger")
        
    return redirect(url_for('novo_lancamento'))
    
@app.route('/pay_bill/<int:id>', methods=['POST'])
@login_required
def pay_bill(id):
    bill = Transaction.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    payment_date = request.form.get('payment_date')
    account_id = request.form.get('account_id')
    try: payment_amount = float(request.form.get('payment_amount'))
    except: payment_amount = bill.amount

    if not payment_date or not account_id:
        return redirect(url_for('index'))

    # Se pagou parcial, cria o restante
    if payment_amount < bill.amount:
        remaining = bill.amount - payment_amount
        new_bill = Transaction(
            description=f"{bill.description} (Restante)", amount=remaining, 
            date=bill.date, due_date=bill.due_date, paid=False, type=bill.type, 
            user_id=current_user.id, category_id=bill.category_id
        )
        db.session.add(new_bill)
    
    bill.amount = payment_amount
    # CORREÇÃO: Removido .date() redundante
    bill.date = datetime.strptime(payment_date, '%Y-%m-%d').date() 
    bill.due_date = bill.date 
    bill.account_id = int(account_id)
    bill.paid = True 
    db.session.commit()
    return redirect(url_for('index'))

@app.route('/delete/<int:id>')
@login_required
def delete_transaction(id):
    t = Transaction.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    db.session.delete(t)
    db.session.commit()
    return redirect(request.referrer or url_for('index'))

# --- CONFIGURAÇÕES ---
@app.route('/configuracoes')
@login_required
def configuracoes():
    return render_template('configuracoes.html', accounts=current_user.accounts, categories=current_user.categories)

@app.route('/configuracoes/conta', methods=['POST'])
@login_required
def nova_conta():
    try:
        initial = float(request.form.get('initial_balance') or 0)
        limit = float(request.form.get('limit') or 0)
        
        closing = int(request.form.get('closing_day') or 1)
        due = int(request.form.get('due_day') or 10)
        
        new_acc = Account(
            name=request.form.get('name'), type=request.form.get('type'), 
            initial_balance=initial, limit=limit,
            closing_day=closing, due_day=due,
            user_id=current_user.id
        )
        db.session.add(new_acc)
        db.session.commit()
    except Exception as e:
        flash(f"Erro: {e}", "danger")
    return redirect(url_for('configuracoes'))

@app.route('/configuracoes/categoria', methods=['POST'])
@login_required
def nova_categoria():
    new_cat = Category(name=request.form.get('name'), type=request.form.get('type'), user_id=current_user.id)
    db.session.add(new_cat); db.session.commit()
    return redirect(url_for('configuracoes'))

@app.route('/delete_account/<int:id>')
@login_required
def delete_account(id):
    acc = Account.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    Transaction.query.filter_by(account_id=id).delete()
    db.session.delete(acc); db.session.commit()
    return redirect(url_for('configuracoes'))

@app.route('/delete_category/<int:id>')
@login_required
def delete_category(id):
    cat = Category.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    db.session.delete(cat); db.session.commit()
    return redirect(url_for('configuracoes'))


# --- ROTAS DE ADMINISTRAÇÃO DE USUÁRIOS ---
@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    # Carrega todos os usuários, exceto o administrador (ID 1)
    users = User.query.filter(User.username != 'admin').all()
    
    # Adicionamos 'today' ao contexto do Jinja para usar na comparação e no default_end_date
    today = date.today()
    default_end_date = (today + timedelta(days=30)).strftime('%Y-%m-%d')
    
    return render_template('admin_users.html', users=users, default_end_date=default_end_date, today=today)

@app.route('/admin/users/create', methods=['POST'])
@login_required
@admin_required
def admin_create_user():
    username = request.form.get('username')
    password = request.form.get('password')
    access_end_date_str = request.form.get('access_end_date')
    
    if User.query.filter_by(username=username).first():
        flash(f'Erro: Usuário "{username}" já existe!', 'danger')
        return redirect(url_for('admin_users'))

    try:
        access_date = datetime.strptime(access_end_date_str, '%Y-%m-%d').date()
        
        # O Admin (ID 1) sempre será o primeiro, então usuários criados pelo admin terão IDs maiores.
        new_user = User(username=username, password=password, access_end_date=access_date)
        db.session.add(new_user)
        # COMMIT 1: Salva o usuário para gerar o new_user.id
        db.session.commit()
        
        # Cria categorias padrão (Mínimo para não dar erro de ForeignKey)
        padrao = [
            Category(name='Salário', type='income', user_id=new_user.id),
            Category(name='Pagamento Fatura', type='expense', user_id=new_user.id),
        ]
        db.session.add_all(padrao)
        # COMMIT 2: Salva as categorias usando o new_user.id
        db.session.commit()

        flash(f'Usuário "{username}" criado com sucesso! Senha: {password}', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao criar usuário: {e}', "danger")
        
    return redirect(url_for('admin_users'))

@app.route('/admin/users/reset_password/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_reset_password(user_id):
    new_password = request.form.get('new_password')
    user = User.query.filter_by(id=user_id).first_or_404()

    try:
        user.password = new_password
        db.session.commit()
        flash(f'Senha de "{user.username}" resetada com sucesso para: {new_password}', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao resetar senha: {e}', 'danger')

    return redirect(url_for('admin_users'))

@app.route('/admin/users/extend_access/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_extend_access(user_id):
    user = User.query.filter_by(id=user_id).first_or_404()
    duration = request.form.get('duration') # '1_week', '1_month', 'forever'

    try:
        if duration == '1_week':
            new_date = user.access_end_date or date.today()
            user.access_end_date = new_date + timedelta(weeks=1)
            message = f'Acesso de "{user.username}" estendido por 1 semana. Nova data: {user.access_end_date.strftime("%d/%m/%Y")}.'
        elif duration == '1_month':
            new_date = user.access_end_date or date.today()
            user.access_end_date = new_date + relativedelta(months=1)
            message = f'Acesso de "{user.username}" estendido por 1 mês. Nova data: {user.access_end_date.strftime("%d/%m/%Y")}.'
        elif duration == 'forever':
            user.access_end_date = None
            message = f'Acesso de "{user.username}" definido como permanente.'
        else:
            flash('Duração de acesso inválida.', 'danger')
            return redirect(url_for('admin_users'))
            
        db.session.commit()
        flash(message, 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao estender acesso: {e}', 'danger')

    return redirect(url_for('admin_users'))
    
@app.route('/admin/users/delete/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_delete_user(user_id):
    user = User.query.filter_by(id=user_id).first_or_404()
    
    try:
        # Excluir todas as dependências antes de excluir o usuário
        Transaction.query.filter_by(user_id=user.id).delete()
        Category.query.filter_by(user_id=user.id).delete()
        Account.query.filter_by(user_id=user.id).delete()
        db.session.delete(user)
        db.session.commit()
        flash(f'Usuário "{user.username}" e todos os seus dados foram excluídos.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir usuário: {e}', 'danger')
        
    return redirect(url_for('admin_users'))

# --- ROTA DE SETUP DO BANCO DE DADOS ---
@app.route('/setup')
def setup():
    with app.app_context():
        try:
            # APAGAR TUDO E CRIAR O NOVO
            db.drop_all() 
            db.create_all()
            
            # Cria o usuário administrador padrão (ID 1)
            if not User.query.filter_by(username='admin').first():
                # Acesso permanente para o admin
                admin_user = User(username='admin', password='123', access_end_date=None)
                db.session.add(admin_user)
                db.session.commit() 

                if admin_user.id is None:
                    return "ERRO GRAVE: Falha ao gerar ID do usuário Admin após o primeiro commit.", 500

                # Cria categorias padrão para o admin (AGORA admin_user.id EXISTE)
                padrao = [
                    Category(name='Salário', type='income', user_id=admin_user.id),
                    Category(name='Pagamento Fatura', type='expense', user_id=admin_user.id),
                    Category(name='Transferência', type='expense', user_id=admin_user.id), # NOVA CATEGORIA
                    Category(name='Alimentação', type='expense', user_id=admin_user.id),
                    Category(name='Lazer', type='expense', user_id=admin_user.id)
                ]
                db.session.add_all(padrao)
                
                db.session.commit()
                return "Banco de dados recriado. Usuário Admin criado (Login: admin / Senha: 123)"
            
            return "Banco de dados atualizado! Usuário Admin já existia."
        
        except Exception as e:
            db.session.rollback()
            return f"Erro fatal durante o setup: {e}", 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000 ,debug=True)