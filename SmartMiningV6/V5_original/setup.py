import json, pathlib, getpass
p=pathlib.Path(__file__).with_name('config.json'); c=json.loads(p.read_text())
print('Configuration locale. Ne communiquez jamais vos secrets.')
if input('Configurer Telegram ? [o/N] ').lower()=='o':
    c['telegram_token']=getpass.getpass('Token BotFather : '); c['chat_id']=input('Chat ID : ')
c['idle_seconds']=60
p.write_text(json.dumps(c,indent=2))
print('Profils de minage a renseigner dans config.json avant lancement. Aucun profil fictif active.')
