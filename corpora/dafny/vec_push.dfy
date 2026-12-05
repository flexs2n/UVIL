method VecPush(len: int, cap: int) returns (len2: int)
  requires len < cap
  ensures len2 == len + 1
{
  len2 := len + 1;
  assert len2 <= cap;
}
