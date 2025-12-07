from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime

db = SQLAlchemy()

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    # IMPORTANTE: Em um sistema real, a senha DEVE ser armazenada com hash (ex: bcrypt/werkzeug.security)
    password = db.Column(db.String(150), nullable=False)
    
    # NOVO CAMPO DE CONTROLE DE ACESSO
    access_end_date = db.Column(db.Date, nullable=True) # Data que o acesso expira
    
    accounts = db.relationship('Account', backref='user', lazy=True)
    categories = db.relationship('Category', backref='user', lazy=True)
    transactions = db.relationship('Transaction', backref='user', lazy=True)

class Account(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    type = db.Column(db.String(20), nullable=False) # 'wallet', 'bank', 'credit_card'
    initial_balance = db.Column(db.Float, default=0.0)
    limit = db.Column(db.Float, default=0.0)
    closing_day = db.Column(db.Integer, default=25) 
    due_day = db.Column(db.Integer, default=5)      
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    transactions = db.relationship('Transaction', backref='account', lazy=True)

class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    type = db.Column(db.String(10), nullable=False) # 'income' ou 'expense'
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    transactions = db.relationship('Transaction', backref='category', lazy=True)

class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    
    date = db.Column(db.Date, nullable=False) 
    due_date = db.Column(db.Date, nullable=True) 
    paid = db.Column(db.Boolean, default=True) 
    
    type = db.Column(db.String(10), nullable=False)
    
    is_installment = db.Column(db.Boolean, default=False)
    installment_number = db.Column(db.Integer, default=1)
    total_installments = db.Column(db.Integer, default=1)
    transaction_group_id = db.Column(db.String(50), nullable=True)
    
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    account_id = db.Column(db.Integer, db.ForeignKey('account.id'), nullable=True)
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=False)