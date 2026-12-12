// SPDX-License-Identifier: GPL-3.0-or-later
package org.localmigration.companion;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.*;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.widget.*;
import android.provider.ContactsContract.*;
import android.provider.ContactsContract;
import android.provider.CalendarContract;
import android.provider.CalendarContract.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;

/** Source preview: explicit local provider access, no network permission. */
public class MainActivity extends Activity {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private TextView status;
    private LinearLayout layout;
    private int action;
    private boolean busy;
    private static final int MAX_BYTES=32*1024*1024, MAX_RECORDS=20000;
    private static final String[] MIMES={CommonDataKinds.StructuredName.CONTENT_ITEM_TYPE,CommonDataKinds.Phone.CONTENT_ITEM_TYPE,CommonDataKinds.Email.CONTENT_ITEM_TYPE};
    private static final String[] DATA={Data.DATA1,Data.DATA2,Data.DATA3,Data.DATA4,Data.DATA5,Data.DATA6,Data.DATA7,Data.DATA8,Data.DATA9};
    private static final String[] EV={Events.TITLE,Events.DESCRIPTION,Events.EVENT_LOCATION,Events.DTSTART,Events.DTEND,Events.EVENT_TIMEZONE,Events.ALL_DAY};
    @Override public void onCreate(Bundle b){
        super.onCreate(b);layout=new LinearLayout(this);layout.setOrientation(LinearLayout.VERTICAL);layout.setPadding(32,48,32,32);
        status=new TextView(this);status.setText("SOURCE PREVIEW — not hardware tested. Basic contact names/phones/emails and simple calendar events only. Keep full VCF/ICS backups. Use local Download, not a cloud document provider.");layout.addView(status);
        button("Export basic contacts",1);button("Import basic contacts locally",2);button("Export simple calendar events",3);button("Import into a local calendar",4);
        ScrollView scroll=new ScrollView(this);scroll.addView(layout);setContentView(scroll);
    }
    private void button(String name,int a){Button b=new Button(this);b.setText(name);b.setOnClickListener(v->begin(a));layout.addView(b);}
    private void begin(int a){if(busy)return;action=a;String read=a<=2?Manifest.permission.READ_CONTACTS:Manifest.permission.READ_CALENDAR;String write=a<=2?Manifest.permission.WRITE_CONTACTS:Manifest.permission.WRITE_CALENDAR;String[] p=(a%2==0)?new String[]{read,write}:new String[]{read};for(String s:p)if(checkSelfPermission(s)!=PackageManager.PERMISSION_GRANTED){requestPermissions(p,90);return;}picker();}
    @Override public void onRequestPermissionsResult(int r,String[] p,int[] g){super.onRequestPermissionsResult(r,p,g);if(r!=90)return;if(g.length==0)return;for(int x:g)if(x!=PackageManager.PERMISSION_GRANTED){status.setText("Permission declined; no records changed.");return;}picker();}
    private void picker(){boolean export=action%2==1;Intent i=new Intent(export?Intent.ACTION_CREATE_DOCUMENT:Intent.ACTION_OPEN_DOCUMENT);i.addCategory(Intent.CATEGORY_OPENABLE);i.setType(export?"application/json":"*/*");i.putExtra(Intent.EXTRA_LOCAL_ONLY,true);if(export)i.putExtra(Intent.EXTRA_TITLE,action==1?"migration-contacts.json":"migration-calendar.json");startActivityForResult(i,action);}
    @Override protected void onActivityResult(int r,int result,Intent data){super.onActivityResult(r,result,data);if(result!=RESULT_OK||data==null||data.getData()==null||r<1||r>4)return;Uri uri=data.getData();if(r%2==1){run(()->exportFile(uri,r));}else{run(()->{JSONObject doc=read(uri);validate(doc,r);runOnUiThread(()->confirm(doc,r));return "File validated. Awaiting import approval.";});}}
    interface Work {String work() throws Exception;}
    private void run(Work w){busy=true;worker.execute(()->{String s;try{s=w.work();}catch(Exception e){s="Operation stopped: "+e.getClass().getSimpleName()+". Some records may already have been inserted; inspect before retrying.";}final String msg=s;runOnUiThread(()->{busy=false;status.setText(msg);});});}
    private Cursor query(Uri u,String[] cols,String sel,String[] args){Cursor c=getContentResolver().query(u,cols,sel,args,null);if(c==null)throw new IllegalStateException("Provider returned no cursor");return c;}
    private JSONObject read(Uri uri)throws Exception{try(InputStream in=getContentResolver().openInputStream(uri);ByteArrayOutputStream out=new ByteArrayOutputStream()){if(in==null)throw new IOException();byte[] b=new byte[8192];int n;while((n=in.read(b))!=-1){if(out.size()+n>MAX_BYTES)throw new IOException("Too large");out.write(b,0,n);}return new JSONObject(out.toString(StandardCharsets.UTF_8.name()));}}
    private static String str(Cursor c,int i){return c.isNull(i)?"":c.getString(i);}
    private JSONArray contactRows(long id,int[] omitted)throws Exception{
        JSONArray rows=new JSONArray();String[] cols=new String[DATA.length+1];cols[0]=Data.MIMETYPE;System.arraycopy(DATA,0,cols,1,DATA.length);
        try(Cursor c=query(Data.CONTENT_URI,cols,Data.RAW_CONTACT_ID+"=?",new String[]{Long.toString(id)})){while(c.moveToNext()){
            String mime=c.getString(0);int kind=Arrays.asList(MIMES).indexOf(mime);if(kind<0){omitted[0]++;continue;}
            JSONArray row=new JSONArray().put(kind);int count=kind==0?9:3;for(int j=1;j<=count;j++)row.put(str(c,j));rows.put(row);
        }}return rows;
    }
    private JSONArray contacts(int[] omitted)throws Exception{JSONArray out=new JSONArray();try(Cursor c=query(RawContacts.CONTENT_URI,new String[]{RawContacts._ID},RawContacts.DELETED+"=0",null)){while(c.moveToNext()){JSONArray rows=contactRows(c.getLong(0),omitted);if(rows.length()>0)out.put(rows);else omitted[0]++;if(out.length()>MAX_RECORDS)throw new IOException("Too many contacts");}}return out;}
    private JSONArray events(int[] omitted,Long calendar)throws Exception{
        String[] cols=Arrays.copyOf(EV,EV.length+6);String[] more={Events.RRULE,Events.RDATE,Events.ORIGINAL_ID,Events.HAS_ALARM,Events.HAS_ATTENDEE_DATA,Events.DELETED};System.arraycopy(more,0,cols,EV.length,more.length);
        JSONArray out=new JSONArray();String sel=calendar==null?null:Events.CALENDAR_ID+"=?";String[] args=calendar==null?null:new String[]{calendar.toString()};
        try(Cursor c=query(Events.CONTENT_URI,cols,sel,args)){while(c.moveToNext()){
            if(c.getInt(12)!=0)continue;
            if(!str(c,7).isEmpty()||!str(c,8).isEmpty()||!c.isNull(9)||c.getInt(10)!=0||c.getInt(11)!=0||c.isNull(3)||c.isNull(4)||c.getLong(4)<=c.getLong(3)||str(c,5).isEmpty()){omitted[0]++;continue;}
            JSONArray row=new JSONArray();for(int i=0;i<3;i++)row.put(str(c,i));row.put(c.getLong(3)).put(c.getLong(4)).put(str(c,5)).put(c.getInt(6));out.put(row);if(out.length()>MAX_RECORDS)throw new IOException("Too many events");
        }}return out;
    }
    private String exportFile(Uri uri,int a)throws Exception{int[] omitted={0};JSONArray records=a==1?contacts(omitted):events(omitted,null);JSONObject doc=new JSONObject().put("format","localmigration/1").put("kind",a==1?"contacts":"calendar").put("records",records).put("omitted",omitted[0]);byte[] bytes=doc.toString().getBytes(StandardCharsets.UTF_8);if(bytes.length>MAX_BYTES)throw new IOException("Too large");try(OutputStream out=getContentResolver().openOutputStream(uri,"w")){if(out==null)throw new IOException();out.write(bytes);}return "Exported "+records.length()+" records; omitted "+omitted[0]+" unsupported fields/events. Copy through desktop tool. Keep full original backup.";}
    private static void text(JSONArray a,int i)throws Exception{if(!(a.get(i) instanceof String)||a.getString(i).length()>65536)throw new JSONException("Invalid text");}
    private static void validate(JSONObject doc,int a)throws Exception{if(!"localmigration/1".equals(doc.getString("format"))||!(a==2?"contacts":"calendar").equals(doc.getString("kind")))throw new JSONException("Wrong format");JSONArray records=doc.getJSONArray("records");if(records.length()>MAX_RECORDS)throw new JSONException("Too many records");for(int i=0;i<records.length();i++){JSONArray row=records.getJSONArray(i);if(a==2){if(row.length()==0||row.length()>500)throw new JSONException("Invalid contact");for(int j=0;j<row.length();j++){JSONArray d=row.getJSONArray(j);int k=d.getInt(0);if(k<0||k>2||d.length()!=(k==0?10:4))throw new JSONException("Invalid field");for(int z=1;z<d.length();z++)text(d,z);if(k>0&&!d.getString(2).isEmpty())Integer.parseInt(d.getString(2));}}else{if(row.length()!=7)throw new JSONException("Invalid event");for(int j=0;j<3;j++)text(row,j);text(row,5);long start=row.getLong(3),end=row.getLong(4);int all=row.getInt(6);if(end<=start||all<0||all>1||row.getString(5).isEmpty()||(all==1&&(!"UTC".equals(row.getString(5))||start%86400000L!=0||end%86400000L!=0)))throw new JSONException("Invalid dates");}}}
    private void confirm(JSONObject doc,int a){try{int count=doc.getJSONArray("records").length();new AlertDialog.Builder(this).setTitle("Approve local import").setMessage("Insert up to "+count+" records. Exact basic-record duplicates are skipped. No existing records will be edited. Source omitted "+doc.optInt("omitted")+" unsupported fields/events. Calendar import requires a writable local calendar.").setNegativeButton("Cancel",null).setPositiveButton("Import",(d,w)->run(()->a==2?importContacts(doc):importEvents(doc))).show();}catch(Exception e){status.setText("Invalid document.");}}
    private static String contactKey(JSONArray rows)throws Exception{ArrayList<String> list=new ArrayList<>();for(int i=0;i<rows.length();i++)list.add(rows.getJSONArray(i).toString());Collections.sort(list);return list.toString();}
    private String importContacts(JSONObject doc)throws Exception{
        JSONArray existing=contacts(new int[]{0}),records=doc.getJSONArray("records");Set<String> keys=new HashSet<>();for(int i=0;i<existing.length();i++)keys.add(contactKey(existing.getJSONArray(i)));int inserted=0,skipped=0;
        String name=RawContacts.getLocalAccountName(this),type=RawContacts.getLocalAccountType(this);
        for(int i=0;i<records.length();i++){JSONArray rows=records.getJSONArray(i);String key=contactKey(rows);if(keys.contains(key)){skipped++;continue;}ArrayList<ContentProviderOperation> ops=new ArrayList<>();ops.add(ContentProviderOperation.newInsert(RawContacts.CONTENT_URI).withValue(RawContacts.ACCOUNT_NAME,name).withValue(RawContacts.ACCOUNT_TYPE,type).build());
            for(int j=0;j<rows.length();j++){JSONArray row=rows.getJSONArray(j);int kind=row.getInt(0);ContentProviderOperation.Builder b=ContentProviderOperation.newInsert(Data.CONTENT_URI).withValueBackReference(Data.RAW_CONTACT_ID,0).withValue(Data.MIMETYPE,MIMES[kind]);for(int k=1;k<row.length();k++){String val=row.getString(k);if(!val.isEmpty()){if(kind>0&&k==2)b.withValue(DATA[k-1],Integer.parseInt(val));else b.withValue(DATA[k-1],val);}}ops.add(b.build());}
            ContentProviderResult[] res=getContentResolver().applyBatch(ContactsContract.AUTHORITY,ops);if(res.length!=ops.size()||res[0].uri==null)throw new IOException("Insert not confirmed");inserted++;keys.add(key);
        }return "Provider accepted "+inserted+" contact inserts; "+skipped+" exact basic matches skipped. Check actual contacts; no provider read-back verification yet.";
    }
    private long localCalendar(){long id=-1;try(Cursor c=query(Calendars.CONTENT_URI,new String[]{Calendars._ID},Calendars.ACCOUNT_TYPE+"=? AND "+Calendars.CALENDAR_ACCESS_LEVEL+">=?",new String[]{CalendarContract.ACCOUNT_TYPE_LOCAL,"500"})){while(c.moveToNext()){if(id!=-1)throw new IllegalStateException("Multiple local calendars; use ICS import instead");id=c.getLong(0);}}if(id<0)throw new IllegalStateException("No writable local calendar");return id;}
    private String importEvents(JSONObject doc)throws Exception{long id=localCalendar();JSONArray existing=events(new int[]{0},id),records=doc.getJSONArray("records");Set<String> keys=new HashSet<>();for(int i=0;i<existing.length();i++)keys.add(existing.getJSONArray(i).toString());int inserted=0,skipped=0;for(int i=0;i<records.length();i++){JSONArray row=records.getJSONArray(i);String key=row.toString();if(keys.contains(key)){skipped++;continue;}ContentValues v=new ContentValues();v.put(Events.CALENDAR_ID,id);for(int j=0;j<3;j++)v.put(EV[j],row.getString(j));v.put(EV[3],row.getLong(3));v.put(EV[4],row.getLong(4));v.put(EV[5],row.getString(5));v.put(EV[6],row.getInt(6));if(getContentResolver().insert(Events.CONTENT_URI,v)==null)throw new IOException("Insert not confirmed");inserted++;keys.add(key);}return "Provider accepted "+inserted+" event inserts; "+skipped+" exact matches skipped. Check calendar; no provider read-back verification yet.";}
}
