method BadStep(len: int, cap: int) returns (len2: int)
  requires len <= cap
{
  len2 := len + 1;
  assert len2 <= cap;
}
