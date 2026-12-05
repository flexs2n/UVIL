method SetGrow(s: set<int>, x: int) returns (t: set<int>)
  ensures |t| <= |s| + 1
{
  t := s + {x};
  assert |t| <= |s| + 1;
}
