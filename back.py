#!/opt/homebrew/bin/python3
#!/bin/python3
import openstack
import json
import etcd3
import yaml
import random
from datetime import datetime, timezone
import os.path
from dotenv import load_dotenv
import logging
import requests
import re
import functools
import multiprocessing
from multiprocessing import Pool


if os.path.exists("./.env"):
    load_dotenv()

logging.basicConfig(format='%(asctime)s:%(levelname)s:%(processName)s:%(message)s', filename='./test-mons.log', \
                    encoding='utf-8', level=logging.INFO, datefmt='%m/%d/%Y %H:%M:%S')
logger = logging.getLogger()
DB_SIZE_MAX = 4*1024*1024*1024
API_URL=""
include_clusters = os.getenv('CLUSTER', "").split(',')
# fill it in if you have regions in you want to avoid in clouds.yaml 
govno_clusters = os.getenv('EXCLUDE', "").split(',')
IAM_API_TOKEN = os.getenv("IAM_API_TOKEN") if "IAM_API_TOKEN" in os.environ else False
PROCESS_NUM = int(os.getenv("PROCESS_NUM")) if "PROCESS_NUM" in os.environ else multiprocessing.cpu_count() - 2
FIXER = True if "FIXER" in os.environ else False
# user agent addition
APPNAME = "MONS"
etcd = etcd3.client()


def log(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        cloud = kwargs.get('cloud', str())
        try:
            logger.info("%s:( %s ) started" % (cloud, func.__name__))
            result = func(*args, **kwargs)
            logger.info("%s:( %s ) done" % (cloud, func.__name__))
            return result
        except Exception as e:
            logger.exception(f"Exception raised in {func.__name__} {cloud}. exception: {str(e)}")
            raise e
    return wrapper


@log
def get_projects(cloud=None, iamPaused=None, appName = "MONS"):
    conn = openstack.connect(cloud=cloud,app_name=appName)
    projects = {p.id: ([p.name, p.cloud_project_id, p.cloud_client_id, True if p.cloud_client_id in iamPaused else False] if hasattr(p,"cloud_client_id") \
      else [p.name, None, None, False]) for p in conn.identity.projects()}
    logger.info("projects number %s region is: %s" % (cloud, len(projects.keys())))
    return (cloud,projects)

def add_project_to_object(projects=dict(),r=None,obj=dict(),project=None):
    if project: 
        pid = project
    else:
        pid = r.project_id
    if pid in projects:
        obj["project_name"] = projects[pid][0]
        obj["g_project"] = projects[pid][1]
        obj["g_client"] = projects[pid][2]
        obj["disabled"] = "iamDisabled" if projects[pid][3] else "iamNotDisabled"
    else:
        obj["project_name"], obj["g_project"], obj["g_client"], obj["disabled"]  = "NA", "NA", "NA", "iamNotDisabled"


# @log
def get_iam_projects(token):
    apiUrl = API_URL
    discoverUri = "/iam/clients"
    url = apiUrl + discoverUri
    authHeader = {"Authorization": token, "content-type": "application/json", "User-Agent": "curl/7.61.0", "charset": "utf-8"}
    params = {"limit": 1000, "offset": 0, "cloud": "paused"}
    r = requests.get(url, headers=authHeader, params=params, timeout=(30,90), allow_redirects=True)
    discover_api = r.text.encode("utf-8")
    logging.info("iam api request: %s %s" %(r.status_code, r.reason))
    # print(discover_api)
    discover_api = json.loads(discover_api)
    # print(discover_api)
    pausedClients = discover_api["results"]
    while discover_api["next"]:
        try:
            discover_api = requests.get(discover_api["next"],headers=authHeader, timeout=(30,90), allow_redirects=True).text.encode("utf-8")
            discover_api = json.loads(discover_api)
        except Exception as error:     
            logging.info("Error occured during IAM collection: %s %s" % (discover_api["next"], error))
            # discover_api = requests.get(apiUrl + discover_api["next"],headers=authHeader)
            continue
        # print(discover_api["next"])
        pausedClients.extend(discover_api["results"])

    logging.info("Number of paused clients: %s"  % (len(pausedClients)))
    return [c["id"] for c in pausedClients]
                

@log
def get_all_disks(**kwargs):
    cloud = kwargs.pop('cloud', None)
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts', None)
    appName = kwargs.pop('appName', 'MONS')
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    cinder_volumes = [v for v in conn.volume.volumes(details=True, all_projects=True)]
    iamPaused = kwargs.pop('iamPaused', list())
    projects = kwargs.pop('projects', list())
    for v in cinder_volumes:
        prefix = "/volumes/"+v.location["region_name"]+"/"+v.id+"/"
        # print(prefix)
        obj = v.to_dict()
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=v,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)
        # etcd.delete(prefix)

@log
def get_all_baremetals(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    baremetal_nodes = [v for v in conn.baremetal.nodes(details=True)]
    # projects = {p.id: p.name for p in conn.identity.projects()}
    for b in baremetal_nodes:
        prefix = "/baremetals/"+b.location["region_name"]+"/"+b.id+"/"
        # print(prefix)
        obj = b.to_dict()
        obj["gcore_tv_updated"] = ts
        # obj["project_name"] = projects[b.project_id] if b.project_id in projects else "NA"
        etcd.put(prefix,json.dumps(obj),lease=lease)
@log
def get_all_routers(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    routers = [v for v in conn.network.routers()]    
    projects = kwargs.pop('projects', list())
    for r in routers:
        prefix = "/routers/"+r.location["region_name"]+"/"+r.id+"/"
        # print(prefix)
        obj = r.to_dict()
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=r,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)

@log
def get_all_servers_and_baremetals(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    servers = [s for s in conn.compute.servers(all_projects=True,details=True)]  
    projects = kwargs.pop('projects', list())
    #print(servers)
    for s in servers:
        prefix = "/servers/"+s.location["region_name"]+"/"+s.id+"/"
        # print(prefix)
        obj = s.to_dict()
        # print(ts)
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=s,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)
    baremetal_nodes = [v for v in conn.baremetal.nodes(details=True)]
    for b in baremetal_nodes:
        prefix = "/baremetals/"+b.location["region_name"]+"/"+b.id+"/"
        # print(prefix)
        obj = b.to_dict()
        obj["gcore_tv_updated"] = ts
        # obj["project_name"] = projects[b.project_id] if b.project_id in projects else "NA"
        if b["instance_id"]: 
            srv = list(filter(lambda server: server["id"] == b["instance_id"], servers))
            # print(srv)
            # print(projects[srv[0].to_dict()["project_id"]])
            # print(srv[0].to_dict()["name"])
            obj["instance_owner"] = projects[srv[0].to_dict()["project_id"]] if srv[0].to_dict()["project_id"] in projects else "NA"
            obj["instance_name"] = srv[0].to_dict()["name"]
            # print(obj,srv[0].to_dict()["name"])
        else:
            obj["instance_owner"] = None
            obj["instance_name"] = None
        etcd.put(prefix,json.dumps(obj),lease=lease)

@log
def get_all_ports(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    ports = [n for n in conn.network.ports()]  
    projects = kwargs.pop('projects', list())
    #print(servers)
    for p in ports:
        prefix = "/ports/"+p.location["region_name"]+"/"+p.id+"/"
        # print(prefix)
        obj = p.to_dict()
        # print(ts)
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=p,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)

@log
def get_all_networks(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    networks = [n for n in conn.network.networks()]
    projects = kwargs.pop('projects', list())
    #print(servers)
    for n in networks:
        prefix = "/networks/"+n.location["region_name"]+"/"+n.id+"/"
        # print(prefix)
        obj = n.to_dict()
        # print(ts)
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=n,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)

@log
def get_all_subnets(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    subnets = [n for n in conn.network.subnets()] 
    projects = kwargs.pop('projects', list())
    #print(servers)
    for s in subnets:
        prefix = "/subnets/"+s.location["region_name"]+"/"+s.id+"/"
        # print(prefix)
        obj = s.to_dict()
        # print(ts)
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=s,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)

@log
def get_all_lbaas(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    try:
        lbs = [l for l in conn.load_balancer.load_balancers()]
    except:
        # print(cloud,"lbaas")
        return(0)    
    projects = kwargs.pop('projects', list())
    for l in lbs:
        prefix = "/lbaas/"+l.location["region_name"]+"/"+l.id+"/"
        obj = l.to_dict()
        obj["gcore_tv_updated"] = ts
        add_project_to_object(r=l,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)
    if FIXER:
        for l in lbs: 
            if l.provisioning_status == "ERROR":
                try:
                    logging.info('cloud %s lbaas: %s trying to failover in %s ' % (cloud, l.id, l.provisioning_status))
                    conn.load_balancer.failover_load_balancer(l.id)
                    logging.info('cloud %s lbaas: %s successfully failovered'% (cloud, l.id))
                except:
                    logging.info('cloud %s lbaas: %s failover failed' % (cloud, l.id))
                    continue

@log
def get_all_amps(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    conn = openstack.connect(cloud=cloud,app_name=appName)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    try:
        amphora_list = [a for a in conn.load_balancer.amphorae()]
    except:
        # print(cloud,"amphoras")
        return(0)
    lbs = [l for l in conn.load_balancer.load_balancers()]
    projects = kwargs.pop('projects', list())
    for a in amphora_list:
        prefix = "/amphoras/"+a.location["region_name"]+"/"+a.id+"/"
        obj = a.to_dict()
        try:
            project_id = [lb.project_id for lb in lbs if lb.id == a.loadbalancer_id ][0]
        except:
            project_id = ""
        obj["project_id"] = project_id
        obj["gcore_tv_updated"] = ts
        add_project_to_object(project=project_id,obj=obj,projects=projects)
        etcd.put(prefix,json.dumps(obj),lease=lease)

@log
def get_all_hypervisors(**kwargs):
    cloud = kwargs.pop('cloud',None)
    appName = kwargs.pop('appName', 'MONS')
    lease = kwargs.pop('lease',3)
    ts = kwargs.pop('ts',None)
    etcd = etcd3.client(host="127.0.0.1",port=2379)
    conn = openstack.connect(cloud=cloud,app_name=appName,compute_api_version='2.73')
    aggregates = conn.compute.aggregates()
    plc = {p.name:p for p in conn.placement.resource_providers()}
    agg_dict = {}
    for a in aggregates:
    #     print(json.dumps(a.to_dict(), indent=4))
        for i in a["hosts"]:
            # print(a["name"],i,a["availability_zone"])
            if i in agg_dict: 
                agg_dict[i].append(a["name"])
            else:
                agg_dict[i] = []
                agg_dict[i].append(a["name"])
    hypers = [h for h in conn.compute.hypervisors(details=True)]
    for h in hypers:
        prefix = "/hypervisors/"+h.location["region_name"]+"/"+h.id+"/"
        # print(prefix)
        obj = h.to_dict()
        if h.name in agg_dict:
            obj["aggs"] = agg_dict[h.name]
        else:
            obj["aggs"] = None
        # print(ts)
        obj["gcore_tv_updated"] = ts
        obj["cpu_ratio"] = "NA"
        obj["ram_ratio"] = "NA"
 ### collect placement
        p = plc[h.name]
        x = conn.placement.resource_provider_inventories(p.id)
        for i in x:
            if i.resource_class == "VCPU":
                obj["cpu_ratio"] = i.allocation_ratio
            if i.resource_class == "MEMORY_MB":
                obj["ram_ratio"] = i.allocation_ratio
        # obj["project_name"] = projects[h.project_id] if h.project_id in projects else "NA"

        etcd.put(prefix,json.dumps(obj),lease=lease)


## wrapper to run in multiprocess way with using kwargs
def f_wrapper(my_data):
    f, kwargs = my_data
    return f(*[], **kwargs)




FUNCTIONS_LIST = [get_all_disks, get_all_servers_and_baremetals, get_all_routers, get_all_amps,\
                   get_all_lbaas, get_all_hypervisors, get_all_networks, get_all_ports, get_all_subnets]

if __name__ == '__main__':
    while True:
        if os.path.exists("clouds.yaml"):
            if include_clusters != [""]:
                clouds = include_clusters
            else: 
                with open("clouds.yaml", 'r') as f:
                    clouds = yaml.safe_load(f)
                    # print(clouds)
                    f.close()
                clouds = [c for c in clouds["clouds"].keys()]
        else: 
            exit(255)
        lease_id = random.randint(3, 2147483647)
        try:
            etcd.lease(7200,lease_id=lease_id)
        except:
            print("lease id is used: ",lease_id," omg")
            exit(255)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%T")
        DB_SIZE = etcd.status().db_size
        print(DB_SIZE,DB_SIZE_MAX)
        if DB_SIZE > DB_SIZE_MAX:
            print("DEFRAGING DB")
            etcd.defragment()
        iamPaused = []
        if IAM_API_TOKEN:
            iamPaused = get_iam_projects(IAM_API_TOKEN)
        clouds = [ i for i in clouds if not (i in govno_clusters or re.search(r'^dev.*',i)) ]
        #get_projects(cloud=i,iamPaused=iamPaused))
        logger.info("working with %s clouds: %s" % (len(clouds), clouds))
        ### create pool for get projects and get all res-s
        pool = Pool(processes=PROCESS_NUM)
        kwargs_list = []
        kwargs_list=[(get_projects, {"cloud": i, "iamPaused": iamPaused, "appName": APPNAME}) for i in clouds]
        clouds_projects = []
        clouds_projects += pool.map(f_wrapper,kwargs_list)
        clouds_projects_dict = {cp[0]: cp[1] for cp in clouds_projects}
        pool.close()
        # print(clouds_projects,clouds_projects_dict)
        # print(clouds)
        for func in FUNCTIONS_LIST:
            with multiprocessing.get_context('spawn').Pool(processes=PROCESS_NUM) as pool1:
                kwargs_list=[(func, {"cloud": i, "lease": lease_id, "ts": ts, "projects":  clouds_projects_dict[i], "appName": APPNAME}) for i in clouds]
                p = pool1.map_async(f_wrapper,kwargs_list)
                p.wait()
                pool1.close()
