import os
def load(): return {'db':os.getenv('SPPG_DB','sppg.sqlite3'),'output':os.getenv('SPPG_OUTPUT','approved.json'),'classifier':os.getenv('LLM_PROVIDER','')}
