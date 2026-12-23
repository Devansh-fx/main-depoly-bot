import asyncio, os, re, json, pathlib, subprocess, shutil
import discord
from discord import app_commands
from discord.ext import commands
OWNER=int(os.environ['OWNER_ID']); TOKEN=os.environ['BOT_TOKEN']
STATE=pathlib.Path(os.environ.get('STATE_DIR','./data')); STATE.mkdir(parents=True,exist_ok=True)
DB=STATE/'instances.json'; lock=asyncio.Lock()
HOST=os.environ['SSH_HOST']; MAX_RAM=int(os.environ['MAX_RAM_MB']); MAX_CPU=int(os.environ['MAX_CPU']); MAX_DISK=int(os.environ['MAX_DISK_GB'])
bot=commands.Bot(command_prefix='!',intents=discord.Intents.default())
def load(): return json.loads(DB.read_text()) if DB.exists() else {}
def save(d):
 p=DB.with_suffix('.tmp'); p.write_text(json.dumps(d,indent=2)); p.replace(DB)
async def run(*args):
 p=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
 try: out,err=await asyncio.wait_for(p.communicate(),600)
 except asyncio.TimeoutError:
  p.kill(); await p.communicate(); raise RuntimeError('Operation timed out; inspect host before retrying.')
 if p.returncode: raise RuntimeError(err.decode(errors='replace')[-500:])
 return out.decode(errors='replace').strip()
def valid(n): return bool(re.fullmatch(r'[a-z][a-z0-9-]{1,30}',n))
async def allowed(i):
 if i.user.id==OWNER: return True
 await i.response.send_message('Owner only.',ephemeral=True); return False
@bot.event
async def on_ready():
 if not getattr(bot,'synced',False): await bot.tree.sync(); bot.synced=True
 print(f'Online: {bot.user}',flush=True)
@bot.tree.command(description='Create an isolated Linux container on this host')
async def deploy(i:discord.Interaction,user:discord.User,name:str,ram_mb:app_commands.Range[int,256,65536],cpu:app_commands.Range[int,1,64],disk_gb:app_commands.Range[int,2,1000],ssh_key:str):
 if not await allowed(i): return
 await i.response.defer(ephemeral=True,thinking=True)
 if not valid(name) or not re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/=]{40,120}(?: [^\r\n]{0,100})?',ssh_key): return await i.followup.send('Invalid name or Ed25519 public key.',ephemeral=True)
 async with lock:
  d=load()
  if name in d or any(sum(x[k] for x in d.values())+v>m for k,v,m in [('ram',ram_mb,MAX_RAM),('cpu',cpu,MAX_CPU),('disk',disk_gb,MAX_DISK)]): return await i.followup.send('Name exists or host allocation budget exceeded.',ephemeral=True)
  port=next((p for p in range(22000,23000) if p not in [x['port'] for x in d.values()]),None)
  if port is None: return await i.followup.send('No free port allocation.',ephemeral=True)
  created=False
  try:
   await run('incus','init','images:ubuntu/24.04',name,'-c',f'limits.memory={ram_mb}MiB','-c',f'limits.cpu={cpu}','-c','security.privileged=false','-c','security.nesting=false','-d',f'root,size={disk_gb}GiB'); created=True
   d[name]={'user':user.id,'ram':ram_mb,'cpu':cpu,'disk':disk_gb,'port':port,'state':'provisioning'}; save(d)
   await run('incus','start',name)
   await run('incus','exec',name,'--','apt-get','update')
   await run('incus','exec',name,'--','apt-get','install','-y','openssh-server','sudo')
   await run('incus','exec',name,'--','useradd','-m','-s','/bin/bash','customer')
   await run('incus','exec',name,'--','usermod','-aG','sudo','customer')
   await run('incus','exec',name,'--','sh','-c','install -d -m 700 -o customer -g customer /home/customer/.ssh; printf "%s\\n" "$1" > /home/customer/.ssh/authorized_keys; chown customer:customer /home/customer/.ssh/authorized_keys; chmod 600 /home/customer/.ssh/authorized_keys; printf "customer ALL=(ALL) NOPASSWD:ALL\\n" > /etc/sudoers.d/customer; chmod 440 /etc/sudoers.d/customer; printf "PasswordAuthentication no\\nPermitRootLogin no\\n" > /etc/ssh/sshd_config.d/00-vps.conf; systemctl restart ssh','sh',ssh_key)
   await run('incus','config','device','add',name,'ssh','proxy',f'listen=tcp:0.0.0.0:{port}','connect=tcp:127.0.0.1:22')
   d[name]['state']='ready'; save(d)
  except Exception as e:
   if created:
    try: await run('incus','delete',name,'--force'); d.pop(name,None); save(d)
    except Exception: pass
   return await i.followup.send(f'Provision failed: {e}',ephemeral=True)
  msg=f'Instance `{name}` ready. SSH: `ssh -p {port} customer@{HOST}`. Use your matching private key. RAM {ram_mb} MiB, CPU {cpu}, disk {disk_gb} GiB.'
  try: await user.send(msg); await i.followup.send('Created; connection details sent privately.',ephemeral=True)
  except discord.HTTPException: await i.followup.send(msg+' (DM failed; share privately.)',ephemeral=True)
@bot.tree.command(name='list-vps',description='List your instances')
async def listing(i:discord.Interaction):
 d=load(); rows=[f'{n}: {x["state"]}, {x["ram"]} MiB / {x["cpu"]} CPU / {x["disk"]} GiB' for n,x in d.items() if i.user.id in (OWNER,x['user'])]; await i.response.send_message(('\n'.join(rows) or 'No instances')[:1900],ephemeral=True)
async def action(i,name,verb):
 async with lock:
  d=load(); x=d.get(name)
  if not x or i.user.id not in (OWNER,x['user']): return await i.response.send_message('Not authorized or not found.',ephemeral=True)
  await i.response.defer(ephemeral=True)
  try: await run('incus',verb,name); await i.followup.send(f'{verb}: {name}',ephemeral=True)
  except Exception as e: await i.followup.send(str(e),ephemeral=True)
@bot.tree.command()
async def start(i:discord.Interaction,name:str): await action(i,name,'start')
@bot.tree.command()
async def stop(i:discord.Interaction,name:str): await action(i,name,'stop')
@bot.tree.command()
async def restart(i:discord.Interaction,name:str): await action(i,name,'restart')
@bot.tree.command()
async def delete(i:discord.Interaction,name:str,confirm:str):
 if not await allowed(i): return
 if confirm!=name: return await i.response.send_message('Type the instance name as confirmation.',ephemeral=True)
 await i.response.defer(ephemeral=True)
 async with lock:
  d=load()
  if name not in d: return await i.followup.send('Not found.',ephemeral=True)
  try: await run('incus','delete',name,'--force'); del d[name]; save(d); await i.followup.send('Deleted.',ephemeral=True)
  except Exception as e: await i.followup.send(str(e),ephemeral=True)
@bot.tree.command()
async def connect(i:discord.Interaction,name:str):
 x=load().get(name)
 if not x or i.user.id not in (OWNER,x['user']): return await i.response.send_message('Not authorized.',ephemeral=True)
 await i.response.send_message(f'`ssh -p {x["port"]} customer@{HOST}`',ephemeral=True)
bot.run(TOKEN)
