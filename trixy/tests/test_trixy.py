import json
from datetime import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from account.models import Account, AccountType
from api.authentication import generate_token
from transaction.models import Budget, BudgetItem, Category, Transaction
from trixy import agent, tools
from trixy.models import TrixyChat, TrixyMessage


def d(day, month=11, hour=12):
    return timezone.make_aware(datetime(2026, month, day, hour, 0))


def llm_msg(content=None, calls=None):
    m = {'role': 'assistant', 'content': content}
    if calls:
        m['tool_calls'] = [{'id': f'c{i}', 'type': 'function',
                            'function': {'name': n, 'arguments': json.dumps(a)}}
                           for i, (n, a) in enumerate(calls)]
    return m


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('a', password='x')
        self.other = User.objects.create_user('b', password='x')
        self.acct = Account.objects.create(user=self.user, name='HDFC *1234', current_balance=Decimal('52000.00'),
                                           type=AccountType.objects.create(name='Bank'))
        self.oacct = Account.objects.create(user=self.other, name='SBI *9999', current_balance=Decimal('1.00'))
        self.food = Category.objects.create(name='Food & Dining')
        self.fuel = Category.objects.create(name='Fuel')

    def txn(self, user, acct, amount, cat=None, day=12, kind='expense', **kw):
        return Transaction.objects.create(user=user, account=acct, category=cat, transaction_type=kind,
                                          amount=Decimal(amount), date=d(day), merchant_raw=kw.pop('m', 'Swiggy'), **kw)


class ToolTests(Base):
    def test_summary_numbers_isolation_transfers(self):
        self.txn(self.user, self.acct, '420.00', self.food)
        self.txn(self.user, self.acct, '580.50', self.fuel, day=13)
        self.txn(self.user, self.acct, '9999.00', self.fuel, day=13, is_transfer=True)
        self.txn(self.user, self.acct, '1000.00', kind='income', day=10)
        self.txn(self.other, self.oacct, '77777.00', self.food)
        r = tools.execute_tool(self.user, 'get_spending_summary',
                               {'start_date': '2026-11-09', 'end_date': '2026-11-15'})
        self.assertTrue(r['ok'])
        self.assertEqual(r['total_spent'], '1000.50')
        self.assertEqual(r['total_income'], '1000.00')
        self.assertEqual(r['transaction_count'], 3)
        self.assertEqual(r['categories'][0]['name'], 'Fuel')
        self.assertNotIn('77777', json.dumps(r))

    def test_summary_uses_user_share(self):
        self.txn(self.user, self.acct, '5000.00', self.food, user_share_amount=Decimal('1250.00'))
        r = tools.execute_tool(self.user, 'get_spending_summary',
                               {'start_date': '2026-11-01', 'end_date': '2026-11-30'})
        self.assertEqual(r['total_spent'], '1250.00')

    def test_bad_dates_and_range(self):
        self.assertFalse(tools.execute_tool(self.user, 'get_spending_summary', {'start_date': 'x', 'end_date': 'y'})['ok'])
        self.assertFalse(tools.execute_tool(self.user, 'get_spending_summary',
                                            {'start_date': '2024-01-01', 'end_date': '2026-01-01'})['ok'])
        self.assertFalse(tools.execute_tool(self.user, 'nope', {})['ok'])

    def test_search(self):
        for i in range(30):
            self.txn(self.user, self.acct, '10.00', self.food)
        self.txn(self.other, self.oacct, '10.00', self.food)
        self.txn(self.user, self.acct, '10.00', self.food, is_transfer=True)
        r = tools.execute_tool(self.user, 'search_transactions', {'merchant': 'swig', 'limit': 999})
        self.assertEqual(len(r['items']), 25)
        self.assertEqual(r['total_count'], 30)
        self.assertEqual(r['items'][0]['type'], 'debit')
        self.assertEqual(r['items'][0]['amount'], '10.00')
        self.assertFalse(tools.execute_tool(self.user, 'search_transactions', {'type': 'bad'})['ok'])

    def test_compare(self):
        self.txn(self.user, self.acct, '100.00', self.food, day=3)
        self.txn(self.user, self.acct, '300.00', self.food, day=12)
        r = tools.execute_tool(self.user, 'compare_periods', {
            'a_start': '2026-11-01', 'a_end': '2026-11-07', 'b_start': '2026-11-08', 'b_end': '2026-11-14'})
        self.assertEqual(r['spent_delta_b_minus_a'], '200.00')
        self.assertEqual(r['category_deltas'][0]['delta_b_minus_a'], '200.00')

    def test_budgets_accounts_categories(self):
        b = Budget.objects.create(user=self.user, name='November', amount=Decimal('0'), period='monthly',
                                  start_date=datetime(2026, 11, 1).date(), end_date=datetime(2026, 11, 30).date())
        BudgetItem.objects.create(budget=b, category=self.food, name='Food', planned_amount=Decimal('1000.00'))
        self.txn(self.user, self.acct, '400.00', self.food)
        r = tools.execute_tool(self.user, 'get_budgets', {})
        self.assertEqual(r['items'][0]['spent'], '400.00')
        self.assertEqual(r['items'][0]['remaining'], '600.00')
        Budget.objects.create(user=self.other, name='Secret', amount=Decimal('5'), period='monthly',
                              start_date=datetime(2026, 11, 1).date())
        self.assertNotIn('Secret', json.dumps(tools.execute_tool(self.user, 'get_budgets', {})))
        r = tools.execute_tool(self.user, 'get_accounts', {})
        self.assertEqual(r['items'][0]['balance'], '52000.00')
        self.assertIn('••1234', r['items'][0]['name'])
        self.assertNotIn('SBI', json.dumps(r))
        r = tools.execute_tool(self.user, 'get_categories', {})
        self.assertIn('Fuel', [c['name'] for c in r['categories']])


# Drop the request-error logger middleware, same pattern as other API tests.
NO_ERR_MW = [m for m in __import__('django.conf', fromlist=['settings']).settings.MIDDLEWARE
             if 'RequestErrorLogger' not in m]


@override_settings(OPENROUTER_API_KEY='test-key', MIDDLEWARE=NO_ERR_MW)
class EndpointTests(Base):
    def setUp(self):
        super().setUp()
        self.c = APIClient()
        self.c.credentials(HTTP_AUTHORIZATION='Token ' + generate_token(self.user))

    @mock.patch('trixy.agent.requests.post')
    def test_send_flow_contract(self, post):
        self.txn(self.user, self.acct, '420.00', self.food)
        resp = lambda m: mock.Mock(status_code=200, json=lambda: {'choices': [{'message': m}]})
        post.side_effect = [
            resp(llm_msg(calls=[('get_spending_summary', {'start_date': '2026-11-09', 'end_date': '2026-11-15'}),
                                ('search_transactions', {'merchant': 'swiggy'})])),
            resp(llm_msg('You spent **₹420**.'))]
        r = self.c.post('/api/trixy/messages/', {'chat_id': None, 'content': 'Summarise last week'}, format='json')
        self.assertEqual(r.status_code, 200)
        a = r.data['assistant_message']
        self.assertEqual(a['status'], 'completed')
        self.assertEqual(a['content'], 'You spent **₹420**.')
        self.assertEqual([s['name'] for s in a['tool_steps']], ['get_spending_summary', 'search_transactions'])
        self.assertEqual(a['tool_steps'][0]['label'], 'Read spending summary · 9 – 15 Nov')
        self.assertEqual({c['type'] for c in a['cards']}, {'spending_summary', 'transactions'})
        self.assertEqual(a['cards'][0]['data']['total_spent'], '420.00')
        self.assertEqual(r.data['user_message']['role'], 'user')
        self.assertEqual(r.data['user_message']['cards'], [])
        self.assertEqual(r.data['chat']['title'], 'Summarise last week')
        # headers sent upstream
        self.assertEqual(post.call_args.kwargs['headers']['X-Title'], 'Traxen')
        cid = r.data['chat']['id']
        lst = self.c.get('/api/trixy/chats/').json()
        self.assertEqual(lst[0]['id'], cid)
        self.assertTrue(lst[0]['last_message_preview'].startswith('You spent'))
        det = self.c.get(f'/api/trixy/chats/{cid}/').json()
        self.assertEqual([m['role'] for m in det['messages']], ['user', 'assistant'])
        # follow-up replays history as plain text
        post.side_effect = [resp(llm_msg('ok'))]
        self.c.post('/api/trixy/messages/', {'chat_id': cid, 'content': 'and today?'}, format='json')
        sent = post.call_args.kwargs['json']['messages']
        self.assertEqual([m['role'] for m in sent], ['system', 'user', 'assistant', 'user'])
        self.assertEqual(self.c.delete(f'/api/trixy/chats/{cid}/').status_code, 204)
        self.assertEqual(TrixyMessage.objects.count(), 0)

    @mock.patch('trixy.agent.requests.post', side_effect=__import__('requests').ConnectionError('secret-key-leak'))
    def test_failure_path(self, post):
        r = self.c.post('/api/trixy/messages/', {'content': 'hi'}, format='json')
        self.assertEqual(r.status_code, 200)
        a = r.data['assistant_message']
        self.assertEqual(a['status'], 'failed')
        self.assertEqual(a['content'], "Sorry, I couldn't answer that right now. Please try again.")
        self.assertNotIn('secret', json.dumps(r.data))
        self.assertEqual(TrixyMessage.objects.filter(role='user').count(), 1)

    def test_validation(self):
        self.assertEqual(self.c.post('/api/trixy/messages/', {'content': ''}, format='json').status_code, 400)
        self.assertEqual(self.c.post('/api/trixy/messages/', {'content': 'x' * 2001}, format='json').status_code, 400)

    @override_settings(OPENROUTER_API_KEY='')
    def test_not_configured(self):
        # assertLogs swaps out django.request's AdminEmailHandler, which crashes on py3.14.
        with self.assertLogs('django.request', level='ERROR'):
            r = self.c.post('/api/trixy/messages/', {'content': 'hi'}, format='json')
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json(), {'detail': 'Trixy is not configured'})

    def test_other_users_chat_404(self):
        chat = TrixyChat.objects.create(user=self.other, title='x')
        self.assertEqual(self.c.get(f'/api/trixy/chats/{chat.id}/').status_code, 404)
        self.assertEqual(self.c.delete(f'/api/trixy/chats/{chat.id}/').status_code, 404)
        self.assertEqual(self.c.post('/api/trixy/messages/', {'chat_id': chat.id, 'content': 'hi'},
                                     format='json').status_code, 404)
        self.assertEqual(self.c.get('/api/trixy/chats/').json(), [])

    def test_auth_required(self):
        anon = APIClient()
        for method, url in (('get', '/api/trixy/chats/'), ('post', '/api/trixy/messages/')):
            self.assertIn(getattr(anon, method)(url).status_code, (401, 403))

    @override_settings(DEBUG=True)
    def test_user_id_bypass_rejected(self):
        anon = APIClient()
        chat = TrixyChat.objects.create(user=self.user, title='x')
        for url in (f'/api/trixy/chats/?user_id={self.user.id}',
                    f'/api/trixy/chats/{chat.id}/?user_id={self.user.id}'):
            self.assertIn(anon.get(url).status_code, (401, 403))
        r = anon.post(f'/api/trixy/messages/?user_id={self.user.id}',
                      {'user_id': self.user.id, 'content': 'hi'}, format='json')
        self.assertIn(r.status_code, (401, 403))


class PreviewTests(TestCase):
    def test_strip_markdown_preview(self):
        from trixy.views import _preview
        md = "## Summary\n**Last week (9–15 Nov)**\n- **Spent:** ₹3,170 across `3` *txns*\n1. _Fuel_ top"
        self.assertEqual(_preview(md, 200),
                         "Summary Last week (9–15 Nov) Spent: ₹3,170 across 3 txns Fuel top")
        self.assertTrue(_preview('word ' * 50).endswith('…'))
        self.assertLessEqual(len(_preview('word ' * 50)), 80)


@override_settings(OPENROUTER_API_KEY='test-key')
class LoopTests(Base):
    @mock.patch('trixy.agent.requests.post')
    def test_round_cap_then_final_without_tools(self, post):
        def fake(url, json=None, **kw):
            m = llm_msg('final') if 'tools' not in json else llm_msg(calls=[('get_categories', {})])
            return mock.Mock(status_code=200, json=lambda: {'choices': [{'message': m}]})
        post.side_effect = fake
        out = agent.run_agent(self.user, [], 'hi')
        self.assertEqual(out['content'], 'final')
        self.assertEqual(len(out['tool_steps']), agent.MAX_ROUNDS)
        self.assertEqual(post.call_count, agent.MAX_ROUNDS + 1)

    @mock.patch('trixy.agent.requests.post')
    def test_retry_without_tools_on_400(self, post):
        bad = mock.Mock(status_code=400, text='no tools', json=lambda: {})
        good = mock.Mock(status_code=200, json=lambda: {'choices': [{'message': llm_msg('plain')}]})
        post.side_effect = [bad, good]
        self.assertEqual(agent.run_agent(self.user, [], 'hi')['content'], 'plain')

    @mock.patch('trixy.agent.requests.post')
    def test_tool_args_never_choose_user(self, post):
        self.txn(self.other, self.oacct, '555.00', self.food)
        resp = lambda m: mock.Mock(status_code=200, json=lambda: {'choices': [{'message': m}]})
        post.side_effect = [resp(llm_msg(calls=[('search_transactions', {'user_id': self.other.id})])),
                            resp(llm_msg('none'))]
        out = agent.run_agent(self.user, [], 'hi')
        self.assertEqual(out['cards'], [])
