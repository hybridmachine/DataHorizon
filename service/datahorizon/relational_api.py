# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI schemas for managed structured tables and query resources."""


def install(schemas,actions):
    column={'type':'object','additionalProperties':False,'required':['name'],'properties':{
        'id':{'type':'string','format':'uuid'},
        'name':{'type':'string','pattern':'^[A-Za-z][A-Za-z0-9_]{0,63}$'},
        'type':{'type':'string','enum':['text','integer','number','boolean','date','time','datetime'],'default':'text'},
        'required':{'type':'boolean','default':False},'unique':{'type':'boolean','default':False}}}
    schemas['TableColumn']=column
    schemas['TableCatalogRequest']={'type':'object','required':['expected_state'],'additionalProperties':False,
        'properties':{'expected_state':{'type':'string','minLength':1}},
        'example':{'expected_state':'copy-from-workbook-info'}}
    actions['table_create']=(['name','columns'],{'name':column['properties']['name'],
        'columns':{'type':'array','minItems':1,'maxItems':256,'items':{'$ref':'#/components/schemas/TableColumn'}}},
        {'name':'Customers','columns':[{'name':'CustomerID','type':'text','required':True,'unique':True},{'name':'Name'}]})
    actions['table_drop']=(['table'],{'table':{'type':'string','minLength':1},'allow_data_loss':{'type':'boolean','default':False}},{'table':'Customers'})
    preview={'name':column['properties']['name'],'sheet':{'type':'string'},'expected_state':{'type':'string','minLength':1},
        'header':{'type':'boolean','default':True},'columns':{'type':'array','minItems':1,'maxItems':256,'items':{'$ref':'#/components/schemas/TableColumn'}},
        'conversion_policy':{'type':'string','enum':['strict','invariant'],'default':'strict'},'preview_clock':{'type':'string'},
        **{key:{'type':'integer','minimum':1,'maximum':1048576 if key.startswith('r') else 16384} for key in ('r1','c1','r2','c2')}}
    schemas['TablePreviewRequest']={'type':'object','required':['expected_state','name'],'properties':preview,
        'example':{'name':'Snapshot','sheet':'Sheet1','r1':1,'r2':1,'c1':1,'c2':1,'header':True,'columns':[{'name':'Value'}],'expected_state':'copy-from-workbook-info'}}
    actions['table_promote']=(['name','columns','review_digest','preview_clock'],{**preview,'review_digest':{'type':'string','pattern':'^[0-9a-f]{64}$'}},
        {'name':'Snapshot','sheet':'Sheet1','r1':1,'r2':1,'c1':1,'c2':1,'header':True,'columns':[{'name':'Value'}],
         'review_digest':'replace-with-reviewed-digest','preview_clock':'2026-11-09T12:00:00'})
    schemas['TableReadRequest']={'type':'object','required':['table','expected_state'],'properties':{
        'cursor':{'type':'string','maxLength':16384},'preview':{'type':'boolean','default':False},'count':{'type':'boolean','default':False},
        'sort':{'type':'array','maxItems':8,'items':{'type':'object','required':['column','direction'],'properties':{'column':{'type':'string','format':'uuid'},'direction':{'type':'string','enum':['asc','desc']}}}},
        'filters':{'type':'array','maxItems':8,'items':{'type':'object','required':['column','op'],'properties':{'column':{'type':'string','format':'uuid'},'op':{'type':'string','enum':['eq','ne','lt','le','gt','ge','contains','is_null','not_null']},'value':{'oneOf':[{'type':'string','nullable':True},{'type':'number'},{'type':'boolean'}]}}}},
        'table':{'type':'string'},'expected_state':{'type':'string'},'after':{'type':'string','pattern':'^[1-9][0-9]{0,18}$'},
        'columns':{'type':'array','maxItems':256,'uniqueItems':True,'items':{'type':'string','format':'uuid'}},
        'record_ids':{'type':'array','minItems':1,'maxItems':256,'uniqueItems':True,'items':{'type':'string','pattern':'^[1-9][0-9]{0,18}$'}},
        'limit':{'type':'integer','minimum':1,'maximum':256,'description':'Combined projected width/height is at most 4,096 values'}},
        'example':{'table':'Customers','expected_state':'copy-from-workbook-info','limit':32}}
    schema={'table':{'type':'string','minLength':1},'name':column['properties']['name'],
        'columns':preview['columns'],'expected_state':preview['expected_state'],'conversion_policy':preview['conversion_policy'],
        'drop_columns':{'type':'array','uniqueItems':True,'maxItems':256,'items':{'type':'string','format':'uuid'}}}
    schemas['TableSchemaPreviewRequest']={'type':'object','required':['table','columns','expected_state'],'properties':schema,
        'example':{'table':'Snapshot','columns':[{'id':'replace-with-current-column-id','name':'Value','type':'number'}],'expected_state':'copy-from-workbook-info'}}
    actions['table_schema']=(['table','columns','review_digest'],{**schema,'review_digest':{'type':'string','pattern':'^[0-9a-f]{64}$'}},
        {'table':'Snapshot','columns':[{'id':'replace-with-current-column-id','name':'Value','type':'number'}],'review_digest':'replace-with-reviewed-digest'})
    scalar={'oneOf':[{'type':'string','nullable':True},{'type':'number'},{'type':'boolean'}]}
    actions['index_create']=(['table','name','columns'],{'table':{'type':'string'},'name':column['properties']['name'],
        'columns':{'type':'array','minItems':1,'maxItems':16,'items':{'type':'object','required':['column','direction'],'properties':{'column':{'type':'string','format':'uuid'},'direction':{'type':'string','enum':['asc','desc']}}}},'unique':{'type':'boolean','default':False}},
        {'table':'Snapshot','name':'SnapshotValueIndex','columns':[{'column':'replace-with-current-column-id','direction':'asc'}]})
    actions['index_drop']=(['index'],{'index':{'type':'string'}},{'index':'SnapshotValueIndex'})
    values={'type':'object','additionalProperties':scalar,'description':'Column IDs or exact catalog names as keys; numbers are finite and all values follow declared types'}
    row_id={'type':'string','pattern':'^[1-9][0-9]{0,18}$'}
    data={'table':{'type':'string','minLength':1},'review_digest':{'type':'string','pattern':'^[0-9a-f]{64}$'},
        'rows':{'type':'array','minItems':1,'maxItems':10000,'items':values},
        'edits':{'type':'array','minItems':1,'maxItems':10000,'items':{'type':'object','additionalProperties':False,'required':['row_id','values'],'properties':{'row_id':row_id,'values':values}}},
        'record_ids':{'type':'array','minItems':1,'maxItems':10000,'uniqueItems':True,'items':row_id}}
    for action,required,example in (
        ('table_insert','rows',{'rows':[{'Value':2}]}),
        ('table_update','edits',{'edits':[{'row_id':'1','values':{'Value':3}}]}),
        ('table_delete','record_ids',{'record_ids':['1']})):
        actions[action]=(['table',required],{'table':data['table'],required:data[required],'review_digest':data['review_digest']},{'table':'Snapshot',**example})
    schemas['TableEditPreviewRequest']={'type':'object','required':['table','action','expected_state'],'properties':{**data,
        'expected_state':preview['expected_state'],'action':{'type':'string','enum':['table_insert','table_update','table_delete']},'blank_as_null':{'type':'boolean','default':False}},
        'description':'Read-only invariant type conversion. Apply the returned canonical operation and digest at the reviewed state. Native constraints and Python rules execute on Apply.',
        'example':{'table':'Snapshot','action':'table_insert','rows':[{'Value':'2.5'}],'expected_state':'copy-from-workbook-info'}}
    relation={key:{'type':'string','minLength':1} for key in ('name','parent_table','parent_column','child_table','child_column')}
    relation.update(on_delete={'type':'string','enum':['restrict'],'default':'restrict'},on_update={'type':'string','enum':['restrict'],'default':'restrict'})
    actions['relationship_create']=(['name','parent_table','parent_column','child_table','child_column'],relation,
        dict(name='ParentChild',parent_table='RelationParents',parent_column='Key',child_table='RelationChildren',child_column='Key'))
    actions['relationship_drop']=(['relationship'],{'relationship':{'type':'string'}},{'relationship':'ParentChild'})
    repair={'relationship':{'type':'string'},'mode':{'type':'string','enum':['update','delete']},'edits':data['edits'],'record_ids':data['record_ids'],'review_digest':data['review_digest']}
    actions['table_repair']=(['relationship','mode','review_digest'],repair,{'relationship':'ParentChild','mode':'update','edits':[{'row_id':'1','values':{'Key':'A'}}],'review_digest':'replace-with-reviewed-digest'})
    schemas['RelationshipRepairRequest']={'type':'object','required':['relationship','mode','expected_state'],'properties':{**repair,'expected_state':preview['expected_state']},'example':{'relationship':'ParentChild','mode':'update','edits':[{'row_id':'1','values':{'Key':'A'}}],'expected_state':'copy-from-workbook-info'}}
    schemas['QueryRunRequest']={'type':'object','required':['job_id','expected_state','sql'],'properties':{
        'job_id':{'type':'string','pattern':'^[A-Za-z0-9_-]{1,64}$'},'expected_state':preview['expected_state'],'sql':{'type':'string','maxLength':65536},
        'parameters':{'type':'array','maxItems':64,'items':{'type':'object','required':['name','type'],'properties':{'name':{'type':'string','pattern':'^[A-Za-z][A-Za-z0-9_]{0,63}$'},'type':column['properties']['type'],'nullable':{'type':'boolean','default':False}}}},
        'values':{'type':'object','additionalProperties':scalar}},'example':{'job_id':'customer-query','expected_state':'copy-from-workbook-info','sql':'SELECT CustomerID, Name FROM Customers WHERE CustomerID = :id','parameters':[{'name':'id','type':'text'}],'values':{'id':'C001'}},
        'description':'One read-only SELECT/CTE over registered user tables. Named typed bindings use invariant conversion; results are ephemeral and require rerun after restart.'}
    schemas['QueryPageRequest']={'type':'object','properties':{'expected_state':preview['expected_state'],'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':256},'columns':{'type':'array','minItems':1,'maxItems':256,'uniqueItems':True,'items':{'type':'string','pattern':'^[0-9]+$'}},'preview':{'type':'boolean','default':False}},'example':{'expected_state':'from-completed-query','offset':0,'limit':64},'description':'At most 256 rows, 4096 projected values and 4 MiB. expected_state is not needed for the rows of a view. Large exact integers are tagged objects with decimal-string values.'}
    schemas['QueryRunRequest']['required']=['job_id','expected_state']
    schemas['QueryRunRequest']['properties']['query']={'type':'string','description':'Saved query name or ID. Stored declarations, dependencies, defaults and result shape are rechecked.'}
    schemas['QueryRunRequest']['properties']['definition_digest']=data['review_digest']
    schemas['QueryRunRequest']['properties'].update(view={'type':'string','description':'Name or ID of a view to read, instead of SQL. Up to eight results of views stay available beside those of SQL. Their rows can still be paged after the data changed; freshness and out_of_date then say so. expected_state is optional'},
        sort={'type':'array','maxItems':8,'items':{'type':'object','required':['column','direction'],'additionalProperties':False,'properties':{'column':{'type':'string','description':'Column name of the view'},'direction':{'type':'string','enum':['asc','desc']}}},'description':'With view only. Without it, the rows come in the order of the view'})
    schemas['QueryRunRequest']['oneOf']=[{'required':[key],'not':{'anyOf':[{'required':[other]} for other in ('sql','query','view') if other!=key]}} for key in ('sql','query','view')]
    schemas['QueryRunRequest']['required']=['job_id']
    schemas['QueryRunRequest']['x-examples']={'sql':schemas['QueryRunRequest']['example'],'view':{'job_id':'open-view','view':'SalesByRegion','sort':[{'column':'Total','direction':'desc'}]}}
    text={'type':'string'};count={'type':'integer','minimum':0};column={'type':'object','required':['id','name'],'properties':{'id':{'type':'string','description':'Ordinal from 0, used in pages and exports'},'name':text}}
    freshness={'type':'string','enum':['current','checking','out_of_date'],'description':'Views only: whether the rows are what the view returns now. checking: arrays are being calculated after an edit, so nobody knows yet. It becomes one of the others by itself; ask again. Only current says that the rows are current'}
    out_of_date={'type':'string','nullable':True,'description':'Views only: why the rows may not be what the view returns, or null when they are current. Look at freshness first: while it is checking, this text says what DataHorizon waits for, not that something changed. It never misses a change made through DataHorizon, and may appear without need. Read the view again for current rows'}
    schemas['QueryJob']={'type':'object','required':['job_id','status','phase','rows_processed','state'],'properties':{'job_id':text,'status':{'type':'string','enum':['running','completed','stale','failed','cancelled']},'phase':text,'rows_processed':count,
        'state':{'type':'string','description':'Workbook state that was read'},'generation':count,'error':{'$ref':'#/components/schemas/Error'},'source_error':{'$ref':'#/components/schemas/Error'},
        'view':{'type':'object','required':['id','name','sort'],'properties':{'id':text,'name':text,'sort':schemas['QueryRunRequest']['properties']['sort']},'description':'Views only: the view that was read'},'freshness':freshness,'out_of_date':out_of_date,
        'result':{'type':'object','description':'When completed','properties':{'columns':{'type':'array','items':column},'row_count':count,'value_count':count,
            'source_errors':{'type':'array','items':{'type':'object','properties':{'source':text,'name':text,'count':count}},'description':'Cells with an error that were read as NULL, for each sheet source'}}}}}
    schemas['QueryPage']={'type':'object','required':['job_id','state','columns','rows','row_count','next_offset'],'properties':{'job_id':text,'state':text,'generation':count,'columns':{'type':'array','items':column},'row_count':count,'next_offset':{'type':'integer','nullable':True},'freshness':freshness,'out_of_date':out_of_date,
        'rows':{'type':'array','items':{'type':'object','required':['row','values','omitted_columns'],'properties':{'row':count,'values':{'type':'array','items':scalar},'omitted_columns':{'type':'array','items':text}}}}}}
    definition={'query':{'type':'string','format':'uuid'},'name':{'type':'string','minLength':1,'maxLength':128},'sql':schemas['QueryRunRequest']['properties']['sql'],'parameters':schemas['QueryRunRequest']['properties']['parameters'],'defaults':{'type':'object','additionalProperties':scalar}}
    schemas['QueryDefinitionRequest']={'type':'object','required':['name','sql','expected_state'],'properties':{**definition,'expected_state':preview['expected_state']},'example':dict(name='Saved snapshot',sql='SELECT Value FROM Snapshot',expected_state='copy-from-workbook-info')}
    schemas['QueryReadRequest']={'type':'object','required':['query','expected_state'],'properties':{'query':{'type':'string'},'expected_state':preview['expected_state']},'example':dict(query='Saved snapshot',expected_state='copy-from-workbook-info')}
    actions['query_save']=(['query','name','sql','review_digest'],{**definition,'review_digest':data['review_digest']},dict(query='replace-with-reviewed-query-id',name='Saved snapshot',sql='SELECT Value FROM Snapshot',review_digest='replace-with-reviewed-digest'))
    actions['query_rename']=(['query','name'],{'query':{'type':'string'},'name':definition['name'],'definition_digest':data['review_digest']},dict(query='Saved snapshot',name='Renamed snapshot'))
    actions['query_delete']=(['query'],{'query':{'type':'string'},'definition_digest':data['review_digest']},dict(query='Renamed snapshot'))
    schemas['RelationalExportRequest']={'type':'object','required':['expected_state'],'properties':{'expected_state':preview['expected_state'],'table':{'type':'string'},'columns':{'type':'array','minItems':1,'maxItems':256,'uniqueItems':True,'items':{'type':'string'}},'sort':schemas['TableReadRequest']['properties']['sort'],'filters':schemas['TableReadRequest']['properties']['filters'],'include_header':{'type':'boolean','default':True},'mode':{'type':'string','enum':['values'],'default':'values'}},'example':dict(table='Snapshot',expected_state='copy-from-workbook-info'),'description':'Complete frozen scope only. Initial interchange tier is 10,000 values including headers and 4 MiB response; larger output rejects without truncation.'}
    schemas['QueryExportRequest']={**{key:value for key,value in schemas['RelationalExportRequest'].items() if key!='required'},'properties':{key:value for key,value in schemas['RelationalExportRequest']['properties'].items() if key not in ('table','sort','filters')},'example':dict(expected_state='from-completed-query'),
        'description':schemas['RelationalExportRequest']['description']+' The rows of a view keep the order they were read in, need no expected_state, and are refused with STALE_RESULT when they are out of date.'}
