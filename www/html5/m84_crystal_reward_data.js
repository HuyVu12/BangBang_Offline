/** Data-only binding for the two audited crystal reward movies.
 * The artwork, names, alpha, transforms and timeline stay intact. Only the
 * first root placement of the empty holder symbol at each of the five holder
 * depths shows a pre-embedded original crystal icon symbol instead (the
 * converter marks those placements). No packet, result, random choice or
 * gameplay is made here.
 */
export function crystalRewardItems(packet,catalog) {
  if(packet?.type!=='settleAward'||packet.kind!==19)return [];
  const group=packet.award?.groups?.[0];
  if(group?.type!==0||!Array.isArray(group.items))return [];
  return group.items.filter(row=>catalog?.items?.[row.itemId]&&Number.isInteger(row.count)&&row.count>0)
    .slice(0,5).map(row=>({itemId:Number(row.itemId),count:row.count}));
}

/** Icon symbol per holder (index 0-4), or the empty holder (52) when unused. */
export function crystalRewardHolderSymbols(rows,catalog) {
  if(!Array.isArray(rows)||rows.length<1||rows.length>5)throw new Error('Invalid crystal reward count.');
  const symbols=[52,52,52,52,52];
  rows.forEach((row,index)=>{
    const id=catalog?.icons?.[row.itemId]?.symbolId;
    if(!Number.isInteger(id)||id<50002||id>50158||(id-50002)%3!==0)
      throw new Error('Unsupported crystal reward icon.');
    symbols[index]=id;
  });
  return symbols;
}

/** CMovieClipLite replays before the terminal frame becomes visible. */
export function crystalQualityFrame(ticks,resource) {
  const n=Number(resource?.cycleFrames);
  return Number.isInteger(n)&&n>0?Math.max(0,Math.floor(ticks))%n:0;
}
