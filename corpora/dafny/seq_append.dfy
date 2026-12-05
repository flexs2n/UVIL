method SeqAppend(s: seq<int>, x: int) returns (t: seq<int>)
  ensures |t| == |s| + 1
{
  t := s + [x];
  assert |t| == |s| + 1;
}
