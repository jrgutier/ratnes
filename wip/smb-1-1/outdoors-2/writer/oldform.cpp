// oldform IN OUT: a compact book (formats 6, 7) written out in the old form (2, 3), which callchk.py, entrychk and links.py read. The code between "namespace pack{" and its end is bw96i.cpp's.
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>
#include <algorithm>
namespace pack{
typedef uint32_t u32;typedef uint64_t u64;typedef uint8_t u8;using std::string;using std::vector;
struct In{const u8*p,*e;void need(size_t n)const{if((size_t)(e-p)<n)throw "the file ends early";}u8 b(){need(1);return *p++;}u32 h(){need(2);u32 v=p[0]|p[1]<<8;p+=2;return v;}u32 w(){need(4);u32 v;memcpy(&v,p,4);p+=4;return v;}
  u32 num(){u32 v=b();if(v<192)return v;if(v==255)return w();u32 l=b();return (v-192)*256+l+192;}void raw(void*o,size_t n){need(n);memcpy(o,p,n);p+=n;}};
struct Out{string&s;void b(u32 v){s+=(char)v;}void h(u32 v){b(v);b(v>>8);}void w(u32 v){s.append((char*)&v,4);}void num(u32 v){if(v<192)b(v);else if(v<16320){v-=192;b(192+(v>>8));b(v);}else{b(255);w(v);}}void raw(const void*p,size_t n){s.append((const char*)p,n);}};
struct Item{u32 a,b,v;bool operator==(const Item&o)const{return a==o.a&&b==o.b&&v==o.v;}bool key(const Item&o)const{return a==o.a&&b==o.b;}bool before(const Item&o)const{return a!=o.a?a<o.a:b<o.b;}};
typedef vector<Item> List;
struct Row{u8 fix[27];u8 val[2048],mask[2048];u32 g;List l[3];Row(){memset(fix,0,sizeof fix);for(int i:{13,14,15,16,17,22})fix[i]=2;memset(val,0,sizeof val);memset(mask,0,sizeof mask);g=0;}
  void ram(const Row&o){memcpy(val,o.val,2048);memcpy(mask,o.mask,2048);}};
// the old form
static void get(In&f,Row&r,const Row&old,bool summed){f.raw(r.fix,27);if(&r!=&old)r.ram(old);u32 n=f.h();while(n--){u32 a=f.h();u32 v=f.b(),m=f.b();if(a>=2048)throw "an address of RAM is too large";r.val[a]=v;r.mask[a]=m;}r.g=f.w();
  for(int k=0;k<3;k++){List&l=r.l[k];l.clear();if(k==2&&!summed)break;n=f.h();l.reserve(n);while(n--){Item x;x.a=k==2?f.w():f.h();x.b=k==1?f.h():0;x.v=f.w();l.push_back(x);}}}
static void put(Out&o,const Row&r,const Row&old,bool summed){o.raw(r.fix,27);u32 n=0;if(memcmp(r.val,old.val,2048)||memcmp(r.mask,old.mask,2048))for(int i=0;i<2048;i++)n+=r.val[i]!=old.val[i]||r.mask[i]!=old.mask[i];o.h(n);if(n)for(int i=0;i<2048;i++)if(r.val[i]!=old.val[i]||r.mask[i]!=old.mask[i]){o.h(i);o.b(r.val[i]);o.b(r.mask[i]);}
  o.w(r.g);for(int k=0;k<(summed?3:2);k++){o.h(r.l[k].size());for(auto&x:r.l[k]){if(k==2)o.w(x.a);else o.h(x.a);if(k==1)o.h(x.b);o.w(x.v);}}}
// the compact form
static u32 edits(string&s,const List&o,const List&n,int k){Out f{s};u32 c=0,keep=0;size_t i=0,j=0;
  while(i<o.size()||j<n.size()){if(i<o.size()&&j<n.size()&&o[i]==n[j]){i++;j++;keep++;continue;}
    int kind=i==o.size()?2:j==n.size()?1:o[i].key(n[j])?0:o[i].before(n[j])?1:2;f.num(keep*4+kind);keep=0;c++;if(kind==1){i++;continue;}if(kind==2){f.num(n[j].a);if(k==1)f.num(n[j].b);}else i++;f.num(n[j].v);j++;}
  return c;}
static void cput(Out&o,const Row&r,const Row&old,bool summed){static thread_local string t[3];u32 h=0,m=0,c[3]={0,0,0};const u8*a=r.fix,*b=old.fix;for(int i=0;i<5;i++)if(memcmp(a+2*i,b+2*i,2))m|=1<<i;if(memcmp(a+10,b+10,2))m|=32;if(memcmp(a+12,b+12,11))m|=64;if(memcmp(a+23,b+23,4))m|=128;if(m)h|=1;
  u32 n=0;if(memcmp(r.val,old.val,2048)||memcmp(r.mask,old.mask,2048))for(int i=0;i<2048;i++)n+=r.val[i]!=old.val[i]||r.mask[i]!=old.mask[i];if(n)h|=2;if(r.g>old.g)h|=4;if(r.g<old.g)h|=8;for(int k=0;k<(summed?3:2);k++){t[k].clear();c[k]=edits(t[k],old.l[k],r.l[k],k);if(c[k])h|=16<<k;}
  o.b(h);if(m){o.b(m);for(int i=0;i<5;i++)if(m>>i&1)o.raw(a+2*i,2);if(m&32)o.raw(a+10,2);if(m&64)o.raw(a+12,11);if(m&128){u32 x,y;memcpy(&x,a+23,4);memcpy(&y,b+23,4);o.num(y-x);}}
  if(n){o.num(n);for(int i=0;i<2048;i++)if(r.val[i]!=old.val[i]||r.mask[i]!=old.mask[i]){o.h(i);o.b(r.val[i]);o.b(r.mask[i]);}}if(h&4)o.num(r.g-old.g);if(h&8)o.num(old.g-r.g);for(int k=0;k<3;k++)if(c[k]){o.num(c[k]);o.raw(t[k].data(),t[k].size());}}
static void cget(In&f,Row&r,const Row&old,bool summed){if(&r!=&old){memcpy(r.fix,old.fix,27);r.ram(old);}u32 h=f.b();if(h&1){u32 m=f.b();for(int i=0;i<5;i++)if(m>>i&1)f.raw(r.fix+2*i,2);if(m&32)f.raw(r.fix+10,2);if(m&64)f.raw(r.fix+12,11);if(m&128){u32 y;memcpy(&y,old.fix+23,4);y-=f.num();memcpy(r.fix+23,&y,4);}}
  if(h&2){u32 n=f.num();while(n--){u32 a=f.h()&2047;r.val[a]=f.b();r.mask[a]=f.b();}}u32 g=old.g;if(h&4)g+=f.num();if(h&8)g-=f.num();r.g=g;
  for(int k=0;k<3;k++){u32 n=h&16<<k&&(k<2||summed)?f.num():0;List out;size_t j=0;const List&o=old.l[k];while(n--){u32 v=f.num();for(u32 z=v/4;z&&j<o.size();z--)out.push_back(o[j++]);if(v%4>1){Item x;x.a=f.num();x.b=k==1?f.num():0;x.v=f.num();out.push_back(x);}else if(j<o.size()){if(v%4==0){Item x=o[j];x.v=f.num();out.push_back(x);}j++;}}
    while(j<o.size())out.push_back(o[j++]);r.l[k].swap(out);}}
// a contract: entry, bytes it may write, puts, exits; last: the entry before (old form: its RAM only)
struct Head{Row entry;vector<u32> w;List puts;vector<Row> exits;};
static void gethead(In&f,Head&c,const Row&last,bool summed){get(f,c.entry,last,summed);u32 n=f.h();c.w.clear();while(n--)c.w.push_back(f.h());for(size_t i=0;i<c.w.size();i++)if(c.w[i]>=2048||(i&&c.w[i]<=c.w[i-1]))throw "the bytes that a contract may write are not in order";n=f.h();c.puts.clear();while(n--){Item x;x.a=f.h();x.b=0;x.v=f.w();c.puts.push_back(x);}n=f.h();c.exits.clear();c.exits.resize(n);for(auto&x:c.exits)get(f,x,c.entry,summed);}
static void puthead(Out&o,const Head&c,const Row&last,bool summed){put(o,c.entry,last,summed);o.h(c.w.size());for(u32 a:c.w)o.h(a);o.h(c.puts.size());for(auto&x:c.puts){o.h(x.a);o.w(x.v);}o.h(c.exits.size());for(auto&x:c.exits)put(o,x,c.entry,summed);}
static void cputhead(Out&o,const Head&c,const Row&last,bool summed){cput(o,c.entry,last,summed);vector<u32> runs;u32 at=0;for(size_t i=0;i<c.w.size();){size_t j=i;while(j<c.w.size()&&c.w[j]==c.w[i]+(j-i))j++;runs.push_back(c.w[i]-at);runs.push_back(j-i);at=c.w[i]+(j-i);i=j;}o.num(runs.size()/2);for(u32 v:runs)o.num(v);
  string t;u32 n=edits(t,List(),c.puts,0);o.num(n);o.raw(t.data(),t.size());o.num(c.exits.size());for(size_t i=0;i<c.exits.size();i++)cput(o,c.exits[i],i?c.exits[i-1]:c.entry,summed);}
static void cgethead(In&f,Head&c,const Row&last,bool summed){cget(f,c.entry,last,summed);u32 n=f.num(),a=0;c.w.clear();while(n--){a+=f.num();u32 m=f.num();while(m--)c.w.push_back(a++&2047);}n=f.num();c.puts.clear();while(n--){f.num();Item x;x.a=f.num();x.b=0;x.v=f.num();c.puts.push_back(x);}n=f.num();c.exits.clear();for(u32 i=0;i<n;i++){c.exits.emplace_back();cget(f,c.exits[i],i?c.exits[i-1]:c.entry,summed);}}
// the rows of a contract
static void list(In&f,string&s,const Row&entry,bool summed){Out o{s};u32 n=f.w();o.w(n);size_t at=s.size();o.w(0);static thread_local Row r[2];const Row*old=&entry;for(u32 i=0;i<n;i++){Row&x=r[i&1];get(f,x,*old,summed);cput(o,x,*old,summed);old=&x;u32 c=f.w(),q=f.b();o.num(c);o.num(q);while(q--)o.num(f.h());}u64 z=s.size()-at-4;if(z>>32)throw "a contract is too long";u32 y=z;memcpy(&s[at],&y,4);}
static void clist(In&f,string&s,const Row&entry,bool summed){Out o{s};u32 n=f.w(),z=f.w();o.w(n);const u8*to=f.p+z;static thread_local Row r[2];const Row*old=&entry;for(u32 i=0;i<n;i++){Row&x=r[i&1];cget(f,x,*old,summed);put(o,x,*old,summed);old=&x;o.w(f.num());u32 q=f.num();o.b(q);while(q--)o.h(f.num());}if(f.p!=to)throw "the length of a contract's rows is wrong";}
}
int main(int n,char**v){FILE*f=fopen(v[1],"rb");std::string b;static char q[1<<20];size_t k;while((k=fread(q,1,sizeof q,f)))b.append(q,k);fclose(f);
  try{pack::In r{(const pack::u8*)b.data(),(const pack::u8*)b.data()+b.size()};const pack::u8*b0=r.p;r.w();uint32_t fm=r.w();if(fm!=6&&fm!=7){puts("not compact");return 1;}bool sum=fm==7;
  auto skip=[&](size_t x){r.need(x);r.p+=x;};uint32_t c=r.h();skip(1026ul*c);r.w();c=r.w();skip(32ul*c);c=r.w();skip(8192ul*c);skip(8192);uint32_t np=r.h();skip(8ul*np);
  if(sum){c=r.w();skip(1024ul*c);c=r.w();while(c--){uint32_t z=r.h();skip(6ul*z);}}c=r.h();if(c!=1){puts("several sides");return 1;}skip(256+(np+7)/8);uint32_t nc=r.w();
  std::string o(b.data(),r.p-b0);uint32_t nf=fm-4;memcpy(&o[4],&nf,4);pack::Out w{o};std::vector<pack::Head> H(nc);pack::Row last;
  for(uint32_t i=0;i<nc;i++){pack::cgethead(r,H[i],last,sum);pack::puthead(w,H[i],last,sum);last=H[i].entry;}
  const pack::u8*a=r.p;c=r.w();while(c--){r.w();r.w();uint32_t z=r.h();skip(4ul*z);}o.append((const char*)a,r.p-a);
  f=fopen(v[2],"wb");fwrite(o.data(),1,o.size(),f);for(uint32_t i=0;i<nc;i++){std::string t;pack::clist(r,t,H[i].entry,sum);fwrite(t.data(),1,t.size(),f);}fclose(f);printf("%u contracts, %ld bytes left\n",nc,(long)(r.e-r.p));}catch(const char*e){puts(e);return 1;}}
