method TriangleBound(a: int, b: int, c: int)
  requires a <= b && b <= c
{
  assert a <= c;
}
