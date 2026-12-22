package.path = table.concat({"./lua/?.lua","./lua/?/init.lua",package.path},";")
local function candidate(t,s,e,text,comment) return {type=t,start=s,_end=e,text=text,comment=comment or ""} end
collectgarbage("collect"); local m0=collectgarbage("count"); local t0=os.clock()
local data = require("eosphoros.eosphoros_opencc_data")
local filter = require("eosphoros.eosphoros_opencc_filter")
data.set_context("", "eosphoros")
local segment={tag="abc",has_tag=function(self,tag) return self.tag==tag end}
local context={input="abcd",composition={back=function() return segment end},get_option=function(_,n) return n=="emoji_cn" end,is_composing=function() return true end}
local function rule(ds) return {triggers={"emoji_cn"},tags={abc=true},prefix="emoji/",mode="append",comment_mode="none",split_mode="emoji",provider=data.create_provider(ds,"raw"),lookup_cache_prefix=ds.."\0raw\0emoji/\0"} end
local env={chain=true,split_pattern="([^|]+)",comment_format="〔%s〕",rules={rule("eosphoros_emoji"),rule("eosphoros_emoji_extra")},_reverse_tags={"reverse_lookup"},_reverse_prefixes={},engine={context=context,schema={page_size=5}}}
local words={}
for line in io.lines("dicts/eosphoros/eosphoros.cizu.dict.yaml") do local w=line:match("^([^\t#]+)\t") if w then words[#words+1]=w end if #words>=20000 then break end end
_G.Candidate=candidate; local n=0; _G.yield=function() n=n+1 end
local function run(page, offset)
  local i=0
  local input={iter=function() return function() i=i+1; if i<=page then return candidate("phrase",0,4,words[(offset+i)%#words+1],"") end end end}
  filter.func(input, env)
end
run(5,0)
local t1=os.clock(); collectgarbage("collect"); local m1=collectgarbage("count")
print(string.format("first key (load emoji tables): %.1f ms, +%.1f MB", (t1-t0)*1000, (m1-m0)/1024))
for _,page in ipairs({5,50}) do
  local N=20000; local s=os.clock()
  for k=1,N do run(page,k*7) end
  local e=os.clock()
  print(string.format("page=%d: %.1f us per key, %.2f us per candidate", page, (e-s)/N*1e6, (e-s)/N/page*1e6))
end
collectgarbage("collect"); print(string.format("steady memory %.1f MB, yielded %d", collectgarbage("count")/1024, n))
