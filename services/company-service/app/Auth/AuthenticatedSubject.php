<?php

namespace App\Auth;

final readonly class AuthenticatedSubject
{
    public function __construct(public string $userId) {}
}
