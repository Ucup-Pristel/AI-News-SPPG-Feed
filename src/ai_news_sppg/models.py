from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
Decision = Literal['relevant','irrelevant','uncertain']
@dataclass(frozen=True)
class Article:
    title:str; url:str; summary:str=''; published:datetime|None=None; source:str=''; stable_id:str=''; image_url:str|None=None; image_provenance:str|None=None; publisher:str=''
@dataclass(frozen=True)
class Result:
    article:Article; decision:Decision; evidence:tuple[str,...]=field(default_factory=tuple)
    region:str|None=None; district:str|None=None; location_label:str|None=None
    incident_status:str='reported'; reasons:tuple[str,...]=field(default_factory=tuple)
@dataclass(frozen=True)
class SourceConfig:
    id:str; publisher:str; url:str; access_type:str='rss'; enabled:bool=False; poll_interval:int=3600; geographic_scope:str=''; last_collection_timestamp:str|None=None; queries:tuple[str,...]=()
    @property
    def name(self): return self.id
